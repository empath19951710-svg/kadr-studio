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

DEMO_CHANNEL = 'UC0000000000000000000000'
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


if __name__ == '__main__':
    unittest.main()
