import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import Handler, ThreadingHTTPServer
from google_api import APIError, Google, duration_seconds, validate_upload_url
from studio import Studio
DEMO_CHANNEL = 'UC_DEMO_RU_CHANNEL_00001'
from tiktok import TikTok


MP4 = b'\x00\x00\x00\x18ftypisom' + b'\x00' * 40
VIDEO = 'BjTARXm1gbo'
SESSION = 'https://youtube.googleapis.com/upload/youtube/v3/videos?upload_id=test'


class FixtureGoogle:
    def __init__(self):
        self.started = 0
        self.offset = 0
        self.drop = False

    def owned_channel(self):
        return {'id': DEMO_CHANNEL}

    def channels(self):
        return [self.owned_channel()]

    def open_upload(self, job, size):
        self.started += 1
        self.audience = job['audience']
        return SESSION

    def transfer(self, session, size, offset=0, content=None):
        if self.drop:
            self.drop = False
            self.offset = 16
            raise APIError(503, 'test interruption')
        if content is None:
            return self.offset, None
        if offset != self.offset:
            raise AssertionError('Resumable upload restarted at an incorrect byte')
        return size, {'id': VIDEO, 'status': {'privacyStatus': 'public', 'uploadStatus': 'uploaded'}}

    def videos(self, ids, owner=False):
        return [{'id': VIDEO, 'snippet': {'channelId': DEMO_CHANNEL, 'publishedAt': '2026-12-05T08:01:30Z'},
                 'status': {'privacyStatus': 'public', 'uploadStatus': 'processed'},
                 'statistics': {'viewCount': '9'}}]


class KadrTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.studio = Studio(self.directory.name)

    def make_draft(self):
        job = self.studio.draft({'title': 'Лёд', 'description': 'Описание', 'audience': False})
        return self.studio.attach(job['id'], 'video', io.BytesIO(MP4), len(MP4))

    def test_resume_and_prevent_duplicate(self):
        job = self.make_draft()
        fixture = FixtureGoogle()
        self.studio.google = fixture
        fixture.drop = True
        payload = {'approve': True, 'version': job['version'], 'channel': DEMO_CHANNEL}
        self.studio.begin_upload(job['id'], payload)
        self.studio.worker.join(3)
        saved = self.studio.store.job(job['id'])
        self.assertEqual(saved['state'], 'retryable')
        self.assertEqual(saved['session'], SESSION)
        self.studio.begin_upload(job['id'], payload)
        self.studio.worker.join(3)
        self.assertEqual(fixture.started, 1)
        self.assertEqual(fixture.audience, 0)
        actual = self.studio.views()[0]
        self.assertEqual(actual['remote_privacy'], 'public')
        self.assertEqual(actual['remote_state'], 'processed')
        self.assertEqual(actual['latest']['views'], 9)
        self.assertNotIn('session', actual)
        self.assertEqual(actual['cutoff'], '2026-12-06T08:01:30Z')
        with self.assertRaises(APIError):
            self.studio.begin_upload(job['id'], payload)

    def test_autopilot_uploads_only_armed_drafts(self):
        from datetime import timedelta
        from google_api import iso, now

        fixture = FixtureGoogle()
        self.studio.google = fixture
        manual = self.make_draft()
        self.assertEqual(self.studio.autopilot_step(), 'idle')
        armed = self.studio.draft({'title': 'Авто', 'description': '', 'schedule': iso(now() + timedelta(hours=2))})
        armed = self.studio.attach(armed['id'], 'video', io.BytesIO(MP4), len(MP4))
        self.studio.arm(armed['id'], {'auto': True})
        self.assertTrue(self.studio.autopilot_step().startswith('started ' + armed['id']))
        self.studio.worker.join(3)
        self.assertEqual(self.studio.store.job(armed['id'])['state'], 'uploaded')
        self.assertEqual(self.studio.store.job(manual['id'])['state'], 'draft')
        self.assertEqual(fixture.started, 1)
        self.assertEqual(self.studio.autopilot_step(), 'idle')
        with self.assertRaises(APIError):
            self.studio.arm(armed['id'], {'auto': True})

    def test_autopilot_backoff_and_stale_schedule(self):
        from datetime import timedelta
        from google_api import iso, now

        fixture = FixtureGoogle()
        fixture.drop = True
        self.studio.google = fixture
        job = self.studio.draft({'title': 'Повтор', 'description': '', 'schedule': iso(now() + timedelta(hours=2))})
        job = self.studio.attach(job['id'], 'video', io.BytesIO(MP4), len(MP4))
        self.studio.arm(job['id'], {'auto': True})
        self.studio.autopilot_step()
        self.studio.worker.join(3)
        saved = self.studio.store.job(job['id'])
        self.assertEqual(saved['state'], 'retryable')
        self.assertEqual(saved['auto_attempts'], 1)
        self.assertEqual(self.studio.autopilot_step(), 'idle')  # ждёт паузу
        self.studio.store.execute('UPDATE jobs SET auto_next=NULL WHERE id=?', (job['id'],))
        self.studio.autopilot_step()
        self.studio.worker.join(3)
        self.assertEqual(self.studio.store.job(job['id'])['state'], 'uploaded')
        self.assertEqual(fixture.started, 1)  # продолжение того же сеанса
        late = self.studio.draft({'title': 'Поздно', 'description': '', 'schedule': iso(now() + timedelta(hours=2))})
        late = self.studio.attach(late['id'], 'video', io.BytesIO(MP4), len(MP4))
        self.studio.arm(late['id'], {'auto': True})
        self.studio.store.execute('UPDATE jobs SET schedule=? WHERE id=?', (iso(now() + timedelta(minutes=3)), late['id']))
        self.assertEqual(self.studio.autopilot_step(), 'idle')
        saved = self.studio.store.job(late['id'])
        self.assertEqual((saved['auto'], saved['state']), (0, 'draft'))
        self.assertIn('10 минут', saved['message'])

    def test_interrupted_upload_resumes_after_restart(self):
        job = self.make_draft()
        self.studio.store.execute("UPDATE jobs SET state='sending',session=? WHERE id=?", (SESSION, job['id']))
        restarted = Studio(self.directory.name)
        saved = restarted.store.job(job['id'])
        self.assertEqual((saved['state'], saved['auto']), ('retryable', 1))

    def test_stale_draft_and_import_rollback(self):
        job = self.make_draft()
        with self.assertRaises(ValueError):
            self.studio.draft({'title': 'Старые данные', 'version': 1}, job['id'])
        manifest = Path(self.directory.name) / 'manifest.json'
        manifest.write_text(json.dumps([{'slug': 'invalid', 'title': 'Видео', 'description': '',
                                         'video': str(manifest.with_name('missing.mp4'))}]), encoding='utf-8')
        with self.assertRaises(FileNotFoundError):
            self.studio.import_manifest(manifest)
        self.assertEqual(len(self.studio.views()), 1)

    def test_tiktok_import_keeps_missing_values(self):
        tt = TikTok(self.studio.store)
        content = 'video_id,title,views,likes,avg_watch,completion\n1234567890123,Проба,400,,7.1,66.1\n'
        tt.import_csv(content, '2026-12-05T12:00:00+03:00')
        result = tt.latest()[0]
        self.assertEqual(result['views'], 400)
        self.assertIsNone(result['likes'])
        self.assertEqual(result['avg_watch'], 7.1)
        self.assertEqual(result['completion'], 66.1)
        with self.assertRaises(ValueError):
            tt.import_csv(content.replace('66.1', '120'), None)
        self.assertEqual(len(tt.latest()), 1)

    def test_google_upload_destination_and_duration(self):
        self.assertEqual(validate_upload_url(SESSION), SESSION)
        with self.assertRaises(APIError):
            validate_upload_url('https://youtube.googleapis.com.attacker.invalid/upload/youtube/v3/videos')
        self.assertEqual(duration_seconds('PT2M24S'), 144)
        self.assertIsNone(duration_seconds('P0D'))
        self.assertIsInstance(self.studio.google, Google)

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
    def test_google_credentials_saved_with_dpapi(self):
        state = self.studio.configure({'target': DEMO_CHANNEL, 'apiKey': 'AIza-test-local-only-1234',
                                       'oauth': {'installed': {
                                           'client_id': 'example.apps.googleusercontent.com',
                                           'client_secret': 'local-test-secret',
                                       }}})
        self.assertTrue(state['hasKey'])
        self.assertTrue(state['hasOAuth'])
        self.assertNotIn('secret', json.dumps(state))
        stored = self.studio.store.one("SELECT value FROM settings WHERE name='google'")['value']
        self.assertNotIn('local-test-secret', stored)
        self.assertEqual(self.studio.google.config()['client_secret'], 'local-test-secret')

    def test_local_api_and_forgery_protection(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.studio = self.studio
        server.tiktok = TikTok(self.studio.store)
        server.state_lock = threading.Lock()
        server.pending = {}
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f'http://127.0.0.1:{server.server_port}'
        with urlopen(base + '/', timeout=4) as response:
            self.assertIn(b'/app.js', response.read())
        payload = json.dumps({'title': 'Local', 'description': '', 'tags': ['физика', 'лёд']}).encode()
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(base + '/api/drafts', data=payload,
                            headers={'X-Kadr': 'local', 'Origin': 'http://example.test'}), timeout=4)
        self.assertEqual(error.exception.code, 403)
        with urlopen(Request(base + '/api/drafts', data=payload,
                             headers={'X-Kadr': 'local', 'Origin': base}), timeout=4) as response:
            created = json.load(response)
        self.assertEqual(created['tags'], ['физика', 'лёд'])
        with urlopen(base + '/api/overview', timeout=4) as response:
            overview = json.load(response)
        self.assertEqual(overview['jobs'][0]['id'], created['id'])
        with urlopen(base + '/api/health', timeout=4) as response:
            self.assertTrue(json.load(response)['ok'])
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(base + f'/api/drafts/{created["id"]}/auto', data=b'{"auto": true}',
                            headers={'X-Kadr': 'local'}), timeout=4)
        self.assertEqual(error.exception.code, 400)  # без MP4 автопубликация не включается
        with urlopen(base + '/api/preflight', timeout=4) as response:
            pf_all = json.load(response)
        self.assertEqual(pf_all['checked'], 1)
        with urlopen(base + f'/api/drafts/{created["id"]}/preflight', timeout=4) as response:
            pf_one = json.load(response)
        self.assertTrue(pf_one['ok'])

    def test_preflight_catches_competitor_and_limits(self):
        from preflight import preflight_job

        bad_ru = {
            'id': 'a' * 32,
            'target': 'youtube_ru',
            'state': 'draft',
            'title': 'Тест',
            'description': 'Описание\n\nТема выпуска в свежем срезе\nhttps://www.youtube.com/watch?v=dQw4w9WgXcQ',
        }
        res_ru = preflight_job(bad_ru, own_youtube_ids={'OWN12345678'})
        self.assertFalse(res_ru['ok'])
        self.assertTrue(any(e.startswith('competitor_boilerplate:') for e in res_ru['errors']))
        self.assertTrue(any(w.startswith('external_youtube_link:') for w in res_ru['warnings']))

        bad_tt = {
            'id': 'b' * 32,
            'target': 'tiktok',
            'state': 'draft',
            'title': 'Title',
            'description': 'x' * 2201,
        }
        res_tt = preflight_job(bad_tt)
        self.assertFalse(res_tt['ok'])
        self.assertTrue(any(e.startswith('tiktok_caption_too_long:') for e in res_tt['errors']))

        clean_job = {
            'id': 'c' * 32,
            'target': 'youtube_ru',
            'state': 'draft',
            'title': 'Шар vs цилиндр: кто быстрее?',
            'description': 'Полный выпуск: https://youtu.be/OWN12345678',
            'tags': ['физика'],
        }
        res_clean = preflight_job(clean_job, own_youtube_ids={'OWN12345678'})
        self.assertTrue(res_clean['ok'])
        self.assertEqual(res_clean['warnings'], [])

        # arm() must refuse competitor boilerplate even with MP4 attached
        created = self.make_draft()
        dummy_mp4 = b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 16
        attached = self.studio.attach(created['id'], 'video', io.BytesIO(dummy_mp4), len(dummy_mp4))
        bad = self.studio.draft({
            'title': 'Bad',
            'description': 'Тема выпуска в свежем срезе\nhttps://youtu.be/dQw4w9WgXcQ',
            'version': attached['version'],
        }, created['id'])
        with self.assertRaisesRegex(ValueError, 'competitor_boilerplate'):
            self.studio.arm(bad['id'], {'auto': True})

    def test_second_instance_cannot_take_port(self):
        from app import KadrServer

        first = KadrServer(('127.0.0.1', 0), Handler)
        self.addCleanup(first.server_close)
        with self.assertRaises(OSError):
            KadrServer(('127.0.0.1', first.server_port), Handler)

    def test_crosspost_four_platforms_stagger_and_same_mode(self):
        from datetime import timedelta
        from google_api import instant, iso, now

        png = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32
        base_sched = iso(now() + timedelta(hours=3))
        src = self.studio.draft({
            'title': 'Почему лёд скользкий?',
            'description': 'Короткий разбор',
            'schedule': base_sched,
            'target': 'youtube_ru',
        })
        src = self.studio.attach(src['id'], 'video', io.BytesIO(MP4), len(MP4))
        src = self.studio.attach(src['id'], 'cover', io.BytesIO(png), len(png))

        res = self.studio.crosspost(src['id'], {
            'targets': ['youtube_en', 'vk', 'tiktok'],
            'schedule_mode': 'stagger',
            'stagger_minutes': 30,
            'copy_cover': True,
            'overrides': {'youtube_en': {'title': 'Why is ice slippery?'}},
        })
        self.assertEqual(len(res['created']), 3)
        self.assertEqual(res['source']['crosspost_group'], res['group_id'])
        self.assertIsNotNone(res['tiktok_job_id'])

        by_target = {j['target']: j for j in [res['source'], *res['created']]}
        self.assertEqual(by_target['youtube_en']['title'], 'Why is ice slippery?')
        self.assertEqual(by_target['tiktok']['auto'], 0)
        self.assertTrue(by_target['vk']['cover'])
        self.assertTrue(by_target['tiktok']['cover'])

        t0 = instant(base_sched)
        self.assertEqual(instant(by_target['youtube_en']['schedule']), t0 + timedelta(minutes=30))
        self.assertEqual(instant(by_target['vk']['schedule']), t0 + timedelta(minutes=60))
        self.assertEqual(instant(by_target['tiktok']['schedule']), t0 + timedelta(minutes=90))

        # Deleting one sibling draft must NOT delete media of other drafts
        vk_id = by_target['vk']['id']
        tt_id = by_target['tiktok']['id']
        self.studio.delete_draft(vk_id)
        tt_row = self.studio.store.job(tt_id)
        self.assertTrue((self.studio.store.media / tt_row['video']).is_file())
        self.assertTrue((self.studio.store.media / tt_row['cover']).is_file())

        # Same-time mode puts all siblings on the exact same slot
        src2 = self.studio.draft({'title': 'В одно время', 'description': '', 'schedule': base_sched})
        src2 = self.studio.attach(src2['id'], 'video', io.BytesIO(MP4), len(MP4))
        res_same = self.studio.crosspost(src2['id'], {'targets': ['vk'], 'schedule_mode': 'same'})
        self.assertEqual(instant(res_same['created'][0]['schedule']), t0)

    def test_crosspost_tiktok_caption_warning_and_rollback(self):
        src = self.studio.draft({
            'title': 'Длинный заголовок ' + ('А' * 65),
            'description': 'x' * 2300,
            'target': 'youtube_ru',
        })
        src = self.studio.attach(src['id'], 'video', io.BytesIO(MP4), len(MP4))

        res = self.studio.crosspost(src['id'], {'targets': ['tiktok'], 'copy_cover': False})
        self.assertEqual(len(res['created']), 1)
        self.assertEqual(res['created'][0]['auto'], 0)
        self.assertTrue(any('2200' in w for w in res['warnings']))
        self.assertFalse(res['preflight']['tiktok']['ok'])

        # Rollback: competitor boilerplate on one target leaves zero orphan drafts
        before_count = len(self.studio.views())
        with self.assertRaisesRegex(ValueError, 'competitor_boilerplate'):
            self.studio.crosspost(src['id'], {
                'targets': ['vk', 'youtube_en'],
                'overrides': {'youtube_en': {'description': 'Тема выпуска в свежем срезе'}},
            })
        self.assertEqual(len(self.studio.views()), before_count)

    def test_crosspost_http_endpoint_and_tiktok_guard(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.studio = self.studio
        server.tiktok = TikTok(self.studio.store)
        server.state_lock = threading.Lock()
        server.pending = {}
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f'http://127.0.0.1:{server.server_port}'

        src = self.make_draft()
        body = json.dumps({'targets': ['vk', 'tiktok'], 'schedule_mode': 'same'}).encode()
        with urlopen(Request(base + f'/api/drafts/{src["id"]}/crosspost', data=body,
                             headers={'X-Kadr': 'local', 'Origin': base, 'Content-Type': 'application/json'}),
                     timeout=4) as response:
            cp = json.load(response)
        self.assertEqual(len(cp['created']), 2)
        tt_job = next(j for j in cp['created'] if j['target'] == 'tiktok')
        self.assertEqual(tt_job['auto'], 0)
        # begin_upload must still reject TikTok
        with self.assertRaises(HTTPError) as err:
            urlopen(Request(base + f'/api/drafts/{tt_job["id"]}/upload',
                            data=json.dumps({'approve': True, 'version': tt_job['version']}).encode(),
                            headers={'X-Kadr': 'local', 'Origin': base, 'Content-Type': 'application/json'}),
                    timeout=4)
        self.assertEqual(err.exception.code, 400)

    def test_unified_stats_aggregation_deltas_and_retention(self):
        from stats import load_unified_stats

        with tempfile.TemporaryDirectory() as rdir:
            rpath = Path(rdir)
            empty = load_unified_stats(days=7, reviews_dir=rpath)
            self.assertFalse(empty['available'])

            prev = {
                'generated_at': '2026-12-21T18:00:00Z',
                'platforms': {
                    'youtube_ru': {
                        'handle': '@demo_community',
                        'channel_stats': {'subscribers': 10},
                        'analytics_30d': {'views': 1000, 'engaged_pct': 58.0, 'watch_minutes': 200},
                        'videos': [
                            {'id': 'v1', 'title': 'Short 1', 'published': '2026-12-20', 'type': 'S', 'duration': 30,
                             'views': 500, 'likes': 10, 'comments': 1,
                             'analytics': {'stay_pct': 60.0, 'avg_sec': 12},
                             'retention': {'s3': 95.0, 's6': 80.0, 's12': 40.0, 's18': 25.0, 's24': 15.0}},
                        ],
                    },
                    'youtube_en': {'handle': '@channel_en', 'channel_stats': {'subscribers': 0}, 'latest_totals': {}, 'videos': []},
                    'tiktok': {'handle': '@creator', 'window_7d': {'count': 2, 'views': 100, 'likes': 2}, 'window_30d': {'count': 4, 'views': 200, 'likes': 4}, 'recent': []},
                    'vk': {'group_id': 1, 'screen_name': 'demo_community', 'members_count': 1, 'totals': {}, 'videos': []},
                },
            }
            curr = {
                'generated_at': '2026-12-22T18:00:00Z',
                'platforms': {
                    'youtube_ru': {
                        'handle': '@demo_community',
                        'channel_stats': {'subscribers': 12},
                        'analytics_30d': {'views': 1400, 'engaged_pct': 64.0, 'watch_minutes': 300},
                        'videos': [
                            {'id': 'v1', 'title': 'Short 1', 'published': '2026-12-20', 'type': 'S', 'duration': 30,
                             'views': 900, 'likes': 20, 'comments': 3,
                             'analytics': {'stay_pct': 68.0, 'avg_sec': 14},
                             'retention': {'s3': 98.0, 's6': 86.0, 's12': 48.0, 's18': 30.0, 's24': 18.0}},
                            {'id': 'v2', 'title': 'Short 2', 'published': '2026-12-10', 'type': 'S', 'duration': 32,
                             'views': 120, 'likes': 1, 'comments': 0,
                             'analytics': {'stay_pct': 45.0, 'avg_sec': 9},
                             'retention': {'s3': 70.0, 's6': 50.0, 's12': 20.0, 's18': 10.0, 's24': 5.0}},
                        ],
                    },
                    'youtube_en': {
                        'handle': '@channel_en',
                        'channel_stats': {'subscribers': 1},
                        'latest_totals': {'scheduled_or_private_count': 1},
                        'videos': [
                            {'id': 'e1', 'title': 'EN Pub', 'published': '2026-12-21', 'type': 'S', 'views': 40, 'likes': 2, 'comments': 0, 'privacy': 'public'},
                            {'id': 'e2', 'title': 'EN Future', 'published': '2026-12-22', 'publish_at': '2026-12-25T15:00:00Z', 'privacy': 'private', 'views': 0, 'likes': 0, 'comments': 0},
                        ],
                    },
                    'tiktok': {
                        'handle': '@creator',
                        'window_7d': {'count': 3, 'views': 250, 'likes': 5, 'comments': 0, 'shares': 1},
                        'window_30d': {'count': 5, 'views': 400, 'likes': 8, 'comments': 1, 'shares': 2},
                        'recent': [{'title': 'TT1', 'published': '2026-12-21', 'views': 150, 'likes': 3, 'comments': 0}],
                    },
                    'vk': {
                        'group_id': 123456789, 'screen_name': 'demo_community', 'members_count': 2,
                        'totals': {'scheduled_count': 1},
                        'videos': [
                            {'id': 10, 'title': 'VK Pub', 'published': '2026-12-21', 'is_future': False, 'views': 15, 'likes': 1, 'comments': 0, 'reposts': 0},
                            {'id': 11, 'title': 'VK Future', 'published': '2026-12-25', 'is_future': True, 'views': 0, 'likes': 0, 'comments': 0, 'reposts': 0},
                        ],
                    },
                },
            }
            (rpath / '2026-12-21.json').write_text(json.dumps(prev), encoding='utf-8')
            (rpath / '2026-12-22.json').write_text(json.dumps(curr), encoding='utf-8')

            s7 = load_unified_stats(days=7, reviews_dir=rpath)
            self.assertTrue(s7['available'])
            self.assertEqual(s7['snapshot_date'], '2026-12-22')
            self.assertEqual(s7['previous_date'], '2026-12-21')
            # 7d excludes v2 (published 2026-12-10) and future EN/VK items
            self.assertEqual(s7['platforms']['youtube_ru']['views'], 900)
            self.assertEqual(s7['platforms']['youtube_ru']['delta']['views'], 400)
            self.assertEqual(s7['platforms']['youtube_ru']['delta']['stay_pct'], 8.0)
            self.assertEqual(s7['platforms']['youtube_en']['videos_count'], 1)
            self.assertEqual(s7['platforms']['tiktok']['views'], 250)
            self.assertEqual(s7['platforms']['vk']['videos_count'], 1)
            self.assertEqual(s7['avg_retention']['s3'], 98.0)
            self.assertEqual(s7['top5'][0]['title'], 'Short 1')

            s30 = load_unified_stats(days=30, reviews_dir=rpath)
            self.assertEqual(s30['platforms']['youtube_ru']['views'], 1020)
            self.assertEqual(s30['avg_retention']['count'], 2)
            self.assertEqual(s30['avg_retention']['s12'], 34.0)

    def test_preferences_i18n_and_yt_en_token_json_validation(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.studio = self.studio
        server.tiktok = TikTok(self.studio.store)
        server.state_lock = threading.Lock()
        server.pending = {}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        base = f'http://127.0.0.1:{server.server_port}'
        headers = {'X-Kadr': 'local', 'Origin': base, 'Content-Type': 'application/json'}

        # i18n asset served cleanly with strict CSP
        with urlopen(f'{base}/i18n.js', timeout=4) as r:
            self.assertEqual(r.status, 200)
            self.assertIn('KADR_I18N', r.read().decode('utf-8'))
            self.assertIn("style-src 'self'", r.headers.get('Content-Security-Policy', ''))

        # Default preferences
        with urlopen(f'{base}/api/preferences', timeout=4) as r:
            prefs = json.loads(r.read())
            self.assertEqual(prefs['profile_name'], 'Empath')
            self.assertEqual(prefs['theme'], 'dark')
            self.assertEqual(prefs['lang'], 'ru')
            self.assertFalse(prefs['onboarding_done'])

        # Update preferences
        req = Request(f'{base}/api/preferences', method='POST', headers=headers,
                      data=json.dumps({'profile_name': 'Studio Lab', 'theme': 'light', 'lang': 'en', 'onboarding_done': True}).encode())
        with urlopen(req, timeout=4) as r:
            updated = json.loads(r.read())
            self.assertEqual(updated, {'profile_name': 'Studio Lab', 'theme': 'light', 'lang': 'en', 'onboarding_done': True})

        # Reject invalid theme / lang / empty name
        for bad in ({'theme': 'neon'}, {'lang': 'de'}, {'profile_name': '   '}):
            req = Request(f'{base}/api/preferences', method='POST', headers=headers, data=json.dumps(bad).encode())
            with self.assertRaises(HTTPError) as ctx:
                urlopen(req, timeout=4)
            self.assertEqual(ctx.exception.code, 400)

        # Reject token_json without refresh/access token
        req = Request(f'{base}/api/platforms/youtube-en/import', method='POST', headers=headers,
                      data=json.dumps({'token_json': {'foo': 'bar'}}).encode())
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req, timeout=4)
        self.assertEqual(ctx.exception.code, 400)

    def test_cover_frames_extract_apply_and_cleanup(self):
        import subprocess
        from cover_frames import frames_dir, resolve_ffmpeg_pair
        ff, _ = resolve_ffmpeg_pair()
        if not ff:
            self.skipTest('FFmpeg not available')
        store = self.studio.store
        job = self.studio.draft({'title': 'Frame test', 'description': 'Desc', 'target': 'youtube_ru'})
        mp4_name = f"{job['id']}-src.mp4"
        mp4_path = store.media / mp4_name
        res = subprocess.run(
            [ff, '-y', '-hide_banner', '-loglevel', 'error',
             '-f', 'lavfi', '-i', 'testsrc=duration=3:size=180x320:rate=10',
             '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(mp4_path)],
            capture_output=True, text=True, timeout=20, check=False
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        with store.connect() as db:
            store.update_job(db, job['id'], {'video': mp4_name})

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.studio = self.studio
        server.tiktok = TikTok(store)
        server.state_lock = threading.Lock()
        server.pending = {}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        base = f'http://127.0.0.1:{server.server_port}'
        headers = {'X-Kadr': 'local', 'Origin': base, 'Content-Type': 'application/json'}
        with urlopen(f"{base}/api/drafts/{job['id']}/cover-frames", timeout=15) as r:
            data = json.loads(r.read())
            self.assertTrue(data['available'])
            self.assertEqual(len(data['frames']), 6)

        with urlopen(f"{base}/api/drafts/{job['id']}/frame/2", timeout=4) as r:
            self.assertEqual(r.headers.get('Content-Type'), 'image/jpeg')
            self.assertGreater(len(r.read()), 500)

        req = Request(f"{base}/api/drafts/{job['id']}/cover-from-frame", method='POST',
                      headers=headers, data=json.dumps({'index': 2}).encode())
        with urlopen(req, timeout=4) as r:
            updated = json.loads(r.read())
            self.assertTrue(updated['cover'])
            stored_cover = store.job(job['id'])['cover']
            self.assertTrue(stored_cover and (store.media / stored_cover).is_file())
            self.assertEqual(updated['version'], job['version'] + 1)

        fdir = frames_dir(store.media, job['id'])
        self.assertTrue(fdir.is_dir())
        self.studio.delete_draft(job['id'])
        self.assertFalse(fdir.exists())

    def test_qc_report_preflight_api_sidecar_and_crosspost(self):
        from preflight import preflight_job
        store = self.studio.store

        src = self.studio.draft({'title': 'QC Video', 'description': 'Полный выпуск: https://youtu.be/OWN12345678', 'target': 'youtube_ru'})
        src = self.studio.attach(src['id'], 'video', io.BytesIO(MP4), len(MP4))

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.studio = self.studio
        server.tiktok = TikTok(store)
        server.state_lock = threading.Lock()
        server.pending = {}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        base = f'http://127.0.0.1:{server.server_port}'
        headers = {'X-Kadr': 'local', 'Origin': base, 'Content-Type': 'application/json'}

        # Attach WARN report via API
        qc_warn = {
            'status': 'WARN',
            'LUFS': -16.4,
            'true_peak': -1.8,
            'av_delta_sec': 0.04,
            'whisper_similarity': 0.94,
            'warnings': ['lufs=-16.4 outside -14±1.5'],
            'fix_hint': 'Перемастерить звук в -14 LUFS.',
        }
        req = Request(f"{base}/api/drafts/{src['id']}/qc", method='POST',
                      headers=headers, data=json.dumps(qc_warn).encode())
        with urlopen(req, timeout=4) as r:
            res = json.loads(r.read())
            self.assertEqual(res['qc']['status'], 'WARN')
            self.assertEqual(res['job']['qc_status'], 'WARN')

        with urlopen(f"{base}/api/drafts/{src['id']}/preflight", timeout=4) as r:
            pf = json.loads(r.read())
            self.assertTrue(pf['ok'])
            self.assertEqual(pf['qc']['status'], 'WARN')
            self.assertEqual(pf['qc']['source'], 'db')
            self.assertIn('Перемастерить звук', pf['qc']['fix_hint'])
            self.assertTrue(any(w.startswith('qc_warn:') for w in pf['warnings']))

        # Crosspost should copy qc_report and warn about non-clickable YouTube URL on TikTok
        cp = self.studio.crosspost(src['id'], {'targets': ['tiktok'], 'schedule_mode': 'same'})
        tt_job = cp['created'][0]
        self.assertEqual(tt_job['qc_status'], 'WARN')
        self.assertTrue(any('tiktok_youtube_url:' in w for w in cp['warnings']))

        # Attach FAIL report and verify ok=False + fix_hint in errors
        qc_fail = {'status': 'FAIL', 'true_peak': -0.3, 'failures': ['true_peak=-0.3 > -1.0 dBFS'], 'fix_hint': 'Снизить пики.'}
        self.studio.attach_qc(src['id'], qc_fail)
        pf_fail = preflight_job(store.job(src['id']), media_dir=store.media)
        self.assertFalse(pf_fail['ok'])
        self.assertEqual(pf_fail['qc']['status'], 'FAIL')
        self.assertTrue(any(e.startswith('qc_fail:') and 'Снизить пики.' in e for e in pf_fail['errors']))

        # Replacing MP4 clears stale qc_report
        self.studio.attach(src['id'], 'video', io.BytesIO(MP4), len(MP4))
        self.assertIsNone(self.studio.redact(store.job(src['id']))['qc_status'])

        # Sidecar qc_report.json next to MP4 is auto-detected
        raw_job = store.job(src['id'])
        sidecar = (store.media / raw_job['video']).with_suffix('.qc_report.json')
        sidecar.write_text(json.dumps({'status': 'PASS', 'LUFS': -14.0, 'av_delta_sec': 0.01}), encoding='utf-8')
        pf_side = preflight_job(raw_job, media_dir=store.media)
        self.assertTrue(pf_side['ok'])
        self.assertEqual(pf_side['qc']['status'], 'PASS')
        self.assertEqual(pf_side['qc']['source'], 'sidecar')

        # Deleting draft removes sidecar cleanup check cleanly
        self.studio.delete_draft(tt_job['id'])

    def test_preflight_tiktok_youtube_url_warning(self):
        from preflight import preflight_job
        res = preflight_job({
            'id': 'd' * 32,
            'target': 'tiktok',
            'state': 'draft',
            'title': 'Short',
            'description': 'Полный разбор: https://www.youtube.com/watch?v=OWN12345678',
        })
        self.assertTrue(res['ok'])
        self.assertTrue(any(w.startswith('tiktok_youtube_url:') for w in res['warnings']))

    def test_vk_upload_schedules_community_postponed_post(self):
        from datetime import timedelta
        from unittest.mock import patch
        from urllib.parse import parse_qs
        from google_api import iso, now
        import platforms

        store = self.studio.store
        store.set('vk-config', {'token': 'tok-test', 'group_id': 123456789, 'expires_at': 9999999999}, secret=True)
        mp4 = store.media / 'vktest.mp4'
        mp4.write_bytes(MP4)
        sched = iso(now() + timedelta(hours=12))
        job = {'title': 'Заголовок VK', 'description': 'Интересный факт', 'privacy': 'public', 'schedule': sched}
        calls = []

        def fake_api_call(url, method='GET', body=None, headers=None, timeout=40):
            params = {k: v[0] for k, v in parse_qs(body.decode()).items()} if body else {}
            calls.append((url, params))
            if url.endswith('/video.save'):
                return 200, {}, {'response': {'upload_url': 'https://pu.vk.com/upload', 'video_id': 999}}
            if url.endswith('/wall.post'):
                return 200, {}, {'response': {'post_id': 42}}
            raise AssertionError(f'Unexpected URL: {url}')

        with patch.object(platforms, 'api_call', side_effect=fake_api_call), \
             patch.object(platforms, '_multipart_upload', return_value={'video_id': 999}):
            res = platforms.upload_vk(store, job, mp4)

        self.assertEqual(res['remote_state'], 'postponed')
        self.assertEqual(res['remote_privacy'], 'scheduled')
        self.assertEqual(res['remote_url'], 'https://vk.ru/wall-123456789_42')
        save_params = calls[0][1]
        post_params = calls[1][1]
        self.assertEqual(save_params['wallpost'], '0')
        self.assertEqual(post_params['owner_id'], '-123456789')
        self.assertEqual(post_params['from_group'], '1')
        self.assertEqual(post_params['attachments'], 'video-123456789_999')
        self.assertIn('Интересный факт', post_params['message'])
        self.assertTrue(int(post_params['publish_date']) > 0)


if __name__ == '__main__':
    unittest.main()
