import argparse
import csv
import html
import io
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cover_frames import extract_cover_frames, frame_file_path
from google_api import APIError, VIDEO_ID, begin_login, now
from platforms import (VK_DEFAULT_GROUP_ID, configure_vk, import_youtube_en_token,
                       import_youtube_en_token_data, platforms_status, publish_tiktok_explicit,
                       tiktok_creator_info)
from preflight import preflight_job, preflight_store
from stats import load_unified_stats, refresh_weekly_stats
from studio import JOB_ID, Studio, video_summary
from tiktok import TikTok


ROOT = Path(__file__).resolve().parent
ASSETS = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
          '/i18n.js': ('i18n.js', 'text/javascript'),
          '/style.css': ('style.css', 'text/css'), '/terms': ('terms.html', 'text/html'),
          '/privacy': ('privacy.html', 'text/html'),
          '/favicon.ico': ('favicon.ico', 'image/x-icon'),
          '/favicon-64.png': ('favicon-64.png', 'image/png'),
          '/kadr_icon_1024.png': ('kadr_icon_1024.png', 'image/png')}
JOB_ROUTE = re.compile(rf'/api/drafts/({JOB_ID})(?:/(video|cover|upload|download|preview|auto|tiktok-post|preflight|delete|crosspost|cover-frames|cover-from-frame|qc))?')
FRAME_ROUTE = re.compile(rf'/api/drafts/({JOB_ID})/frame/([0-7])')
DEFAULT_PREFS = {'profile_name': 'Empath', 'theme': 'dark', 'lang': 'ru', 'onboarding_done': False}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' "
       "https://i.ytimg.com https://*.ytimg.com https://*.tiktokcdn.com https://*.tiktokcdn-eu.com https://*.tiktokcdn-us.com; "
       "media-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    server_version = 'Kadr'
    sys_version = ''

    @property
    def studio(self):
        return self.server.studio

    @property
    def base(self):
        return f'http://127.0.0.1:{self.server.server_port}'

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def log_message(self, *_):
        pass

    def dispatch(self, write):
        if self.headers.get('Host') != self.base.removeprefix('http://'):
            self.send_json({'error': 'Откройте приложение по адресу 127.0.0.1.'}, 403)
            return
        if write and (self.headers.get('X-Kadr') != 'local' or self.headers.get('Origin') not in (None, self.base)):
            self.send_json({'error': 'Сохранение разрешено из локального интерфейса.'}, 403)
            return
        self.connection.settimeout(45)
        path = urlsplit(self.path)
        query = {key: values[-1] for key, values in parse_qs(path.query).items()}
        try:
            response = self.route(path.path, query, write)
            if response is not None:
                self.send_json(response)
        except APIError as error:
            self.send_json({'error': str(error)}, error.status if 400 <= error.status < 600 else 502)
        except (ValueError, KeyError, TypeError, UnicodeError) as error:
            self.send_json({'error': str(error) or 'Проверьте параметры запроса.'}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except OSError:
            self.send_json({'error': 'Локальные данные недоступны. Проверьте права на папку приложения.'}, 500)

    def route(self, path, query, write):
        studio, tiktok = self.studio, self.server.tiktok
        if not write and path in ASSETS:
            filename, mime = ASSETS[path]
            content_type = mime if mime.startswith('image/') else f'{mime}; charset=utf-8'
            self.send_data((ROOT / 'web' / filename).read_bytes(), content_type)
            return
        if not write and path.startswith('/oauth/'):
            return self.oauth_callback(path, query)
        if write and path in ('/api/google/connect', '/api/tiktok/connect'):
            service = path.split('/')[2]
            callback = f'{self.base}/oauth/{service}'
            if service == 'google':
                cfg = studio.google.config()
                if not cfg.get('client_id'):
                    raise APIError(401, 'Добавьте OAuth JSON от Google.')
                state, verifier, url = begin_login(cfg['client_id'], callback)
            else:
                state, verifier, url = tiktok.begin(callback)
            with self.server.state_lock:
                self.server.pending = {key: value for key, value in self.server.pending.items()
                                       if value[2] > time.monotonic()}
                self.server.pending[state] = (service, verifier, time.monotonic() + 600)
            return {'url': url}
        if path == '/api/overview' and not write:
            return {'google': studio.config(), 'tiktok': tiktok.status(), 'jobs': studio.views()}
        if path == '/api/health' and not write:
            worker = studio.worker
            return {'ok': True, 'service': 'kadr', 'version': 2, 'pid': os.getpid(), 'started': studio.started,
                    'uploading': bool(worker and worker.is_alive()), 'autopilot': studio.autopilot_status}
        if path == '/api/google/settings' and write:
            return studio.configure(self.json_body())
        if path == '/api/tiktok/settings' and write:
            return tiktok.configure(self.json_body())
        if path == '/api/tiktok/sync' and write:
            return tiktok.collect()
        if path == '/api/tiktok/data' and not write:
            return {'rows': tiktok.latest(), 'profile': tiktok.status()}
        if path == '/api/tiktok/creator-info' and not write:
            return tiktok_creator_info(studio.store, tiktok)
        if path == '/tiktok-history.csv' and not write:
            output = io.StringIO(newline='')
            fields = ('source', 'video', 'checked', 'views', 'likes', 'comments', 'shares', 'avg_watch', 'completion')
            writer = csv.DictWriter(output, fieldnames=fields)
            writer.writeheader()
            writer.writerows(tiktok.history())
            self.send_data(output.getvalue().encode('utf-8-sig'), 'text/csv; charset=utf-8',
                           download='tiktok-history.csv')
            return
        if path == '/api/tiktok/import' and write:
            body = self.json_body(3 * 1024 * 1024)
            return tiktok.import_csv(body['csv'].lstrip('\ufeff'), body.get('checked'))
        if path == '/api/trends' and not write:
            topic = query.get('q', '').strip()
            days = int(query.get('days', 14))
            language = query.get('lang', 'ru')
            if not (1 <= len(topic) <= 120 and days in (7, 14, 30) and language in ('ru', 'en')):
                raise ValueError('Укажите тему, язык и период поиска.')
            return {'rows': studio.google.trends(topic, days, language)}
        if path == '/api/ideas':
            if write:
                data = self.json_body()
                id = data.get('id', '')
                if not VIDEO_ID.fullmatch(id):
                    raise ValueError('Проверьте идентификатор ролика.')
                count = studio.store.execute('INSERT OR IGNORE INTO ideas(video_id,title,channel) VALUES(?,?,?)',
                    (id, str(data.get('title', ''))[:200], str(data.get('channel', ''))[:150]))
                return {'saved': bool(count)}
            return {'rows': studio.store.rows('SELECT * FROM ideas ORDER BY saved DESC')}
        if path == '/api/channel' and not write:
            return {'rows': [video_summary(item) for item in studio.google.latest_videos()]}
        if path == '/api/analytics' and not write:
            start = date.fromisoformat(query['start'])
            end = date.fromisoformat(query['end'])
            video = query.get('video')
            retention = query.get('retention') == 'true'
            if (start > end or end > now().date() or end - start > timedelta(days=366)
                    or (video and not VIDEO_ID.fullmatch(video)) or (retention and not video)):
                raise ValueError('Проверьте даты и видео в отчёте.')
            return studio.google.analytics(start.isoformat(), end.isoformat(), video, retention)
        if path == '/api/platforms' and not write:
            return platforms_status(studio.store, studio.google, tiktok)
        if path == '/api/platforms/vk' and not write:
            acct = studio.store.get('vk-account')
            cfg = studio.store.get('vk-config', {}, secret=True) or {}
            return {
                'connected': bool((cfg.get('token') or cfg.get('refresh_token')) and acct),
                'account': acct,
                'auto_refresh': bool(cfg.get('refresh_token') and cfg.get('device_id')),
            }
        if path == '/api/preflight' and not write:
            return preflight_store(studio.store)
        if path == '/api/stats' and not write:
            days = int(query.get('days', 30))
            platform = query.get('platform', 'all')
            return load_unified_stats(days=days, platform=platform)
        if path == '/api/stats/refresh' and write:
            body = self.json_body()
            return refresh_weekly_stats(days=int(body.get('days', 30)), platform=body.get('platform', 'all'))
        if path == '/api/platforms/vk' and write:
            body = self.json_body()
            return configure_vk(
                studio.store,
                body.get('token', ''),
                body.get('group_id', VK_DEFAULT_GROUP_ID),
                refresh_token=body.get('refresh_token'),
                device_id=body.get('device_id'),
                expires_in=body.get('expires_in'),
                client_id=body.get('client_id'),
            )
        if path == '/api/preferences':
            if not write:
                saved = studio.store.get('preferences', {}) or {}
                return {**DEFAULT_PREFS, **{k: saved[k] for k in DEFAULT_PREFS if k in saved}}
            body = self.json_body()
            saved = {**DEFAULT_PREFS, **(studio.store.get('preferences', {}) or {})}
            if 'profile_name' in body:
                name = str(body['profile_name']).strip()
                if not (1 <= len(name) <= 40):
                    raise ValueError('Имя профиля должно быть от 1 до 40 символов.')
                saved['profile_name'] = name
            if 'theme' in body:
                if body['theme'] not in ('dark', 'light'):
                    raise ValueError('Тема должна быть dark или light.')
                saved['theme'] = body['theme']
            if 'lang' in body:
                if body['lang'] not in ('ru', 'en'):
                    raise ValueError('Язык должен быть ru или en.')
                saved['lang'] = body['lang']
            if 'onboarding_done' in body:
                saved['onboarding_done'] = bool(body['onboarding_done'])
            studio.store.set('preferences', saved)
            return saved
        if path == '/api/platforms/youtube-en/import' and write:
            body = self.json_body()
            if isinstance(body.get('token_json'), dict):
                return import_youtube_en_token_data(studio.store, body['token_json'])
            return import_youtube_en_token(studio.store, body.get('token_path', ''))
        if path == '/api/publish-batch' and write:
            body = self.json_body(2 * 1024 * 1024)
            return studio.stage_local_batch(body.get('items') or [])
        if path == '/api/youtube/sync' and write:
            return studio.sync()
        if path == '/api/drafts' and write:
            return studio.draft(self.json_body())
        frame_match = FRAME_ROUTE.fullmatch(path)
        if frame_match and not write:
            id, idx = frame_match.groups()
            try:
                fpath = frame_file_path(studio.store.media, id, int(idx))
            except FileNotFoundError as exc:
                raise APIError(404, str(exc))
            self.send_data(fpath.read_bytes(), 'image/jpeg')
            return
        job_match = JOB_ROUTE.fullmatch(path)
        if job_match:
            id, action = job_match.groups()
            if write and not action:
                return studio.draft(self.json_body(), id)
            if write and action in ('video', 'cover'):
                return studio.attach(id, action, self.rfile, int(self.headers.get('Content-Length', 0)))
            if write and action == 'upload':
                return studio.begin_upload(id, self.json_body())
            if write and action == 'delete':
                return studio.delete_draft(id)
            if write and action == 'crosspost':
                return studio.crosspost(id, self.json_body())
            if write and action == 'cover-from-frame':
                body = self.json_body()
                return studio.set_cover_from_frame(id, body.get('index'))
            if write and action == 'qc':
                return studio.attach_qc(id, self.json_body())
            if not write and action == 'cover-frames':
                job = studio.store.job(id)
                if not job:
                    raise APIError(404, 'Черновик не найден.')
                if not job.get('video'):
                    raise ValueError('Сначала прикрепите MP4 к черновику.')
                refresh = query.get('refresh') == '1'
                return extract_cover_frames(studio.store.media, id, job['video'], refresh=refresh)
            if write and action == 'auto':
                return studio.arm(id, self.json_body())
            if write and action == 'tiktok-post':
                job = studio.store.job(id)
                if not job or not job.get('video'):
                    raise ValueError('У черновика нет прикреплённого MP4.')
                res = publish_tiktok_explicit(
                    studio.store, tiktok, job, studio.store.media / job['video'], self.json_body()
                )
                fields = {
                    'state': 'uploaded',
                    'progress': 100,
                    'channel': res.get('channel'),
                    'remote_url': res.get('remote_url'),
                    'remote_state': res.get('remote_state'),
                    'remote_privacy': res.get('remote_privacy'),
                    'message': None,
                    'auto': 0,
                    'auto_next': None,
                }
                with studio.store.connect() as db:
                    studio.store.update_job(db, id, fields)
                return {'job': studio.redact(studio.store.job(id)), 'result': res}
            if not write and action == 'preflight':
                job = studio.store.job(id)
                if not job:
                    raise APIError(404, 'Черновик не найден.')
                own_ids = {
                    r['youtube_id']
                    for r in studio.store.rows('SELECT youtube_id FROM jobs WHERE youtube_id IS NOT NULL')
                    if r.get('youtube_id')
                }
                return preflight_job(job, media_dir=studio.store.media, own_youtube_ids=own_ids)
            if not write and action in ('cover', 'download', 'preview'):
                return self.media(id, action)
            if not write and not action:
                job = studio.store.job(id)
                if job:
                    return studio.redact(job)
        if not write and path == '/tiktok-template.csv':
            self.send_data(b'video_id,title,views,likes,comments,shares,avg_watch,completion\r\n',
                           'text/csv; charset=utf-8', download='tiktok-template.csv')
            return
        raise APIError(404, 'Страница не найдена.')

    def media(self, id, action):
        job = self.studio.store.job(id)
        kind = 'video' if action in ('download', 'preview') else 'cover'
        if not job or not job[kind]:
            raise APIError(404, 'Файл не найден.')
        file = self.studio.store.media / job[kind]
        if not file.is_file():
            raise APIError(404, 'Локальный файл не найден.')
        if kind == 'cover':
            mime = 'image/png' if file.suffix == '.png' else 'image/jpeg'
            self.send_data(file.read_bytes(), mime)
        else:
            dl = f'{id}.mp4' if action == 'download' else None
            self.headers_for('video/mp4', file.stat().st_size, 200, dl)
            with file.open('rb') as body:
                shutil.copyfileobj(body, self.wfile)

    def oauth_callback(self, path, query):
        with self.server.state_lock:
            pending = self.server.pending.pop(query.get('state'), None)
        if not pending or pending[2] < time.monotonic() or path != f'/oauth/{pending[0]}':
            raise APIError(400, 'Ссылка входа устарела. Начните вход в приложении.')
        code = query.get('code')
        message = 'Подключение подтверждено.'
        if not code:
            message = 'Подключение не завершилось. Вернитесь в настройки и повторите.'
        else:
            try:
                if pending[0] == 'google':
                    self.studio.google.authenticate(code, pending[1], f'{self.base}{path}')
                else:
                    self.server.tiktok.complete(code, pending[1], f'{self.base}{path}')
            except APIError as error:
                message = str(error)
        page = ('<!doctype html><html lang="ru"><meta charset="utf-8"><title>Кадр</title>'
                '<link rel="stylesheet" href="/style.css"><main class="callback"><h1>'
                + html.escape(message) + '</h1><a class="button primary" href="/#settings">'
                'Вернуться в «Кадр»</a></main></html>')
        self.send_data(page.encode(), 'text/html; charset=utf-8')

    def json_body(self, limit=256 * 1024):
        size = int(self.headers.get('Content-Length', 0))
        if not 0 < size <= limit:
            raise ValueError('Пустой или слишком большой запрос.')
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError('Запрос должен быть объектом JSON.')
        return data

    def headers_for(self, mime, size, status, download=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(size))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', CSP)
        if download:
            self.send_header('Content-Disposition', f'attachment; filename="{download}"')
        self.end_headers()

    def send_data(self, data, mime, status=200, download=None):
        self.headers_for(mime, len(data), status, download)
        self.wfile.write(data)

    def send_json(self, data, status=200):
        self.send_data(json.dumps(data, ensure_ascii=False).encode(), 'application/json; charset=utf-8', status)


class KadrServer(ThreadingHTTPServer):
    # На Windows SO_REUSEADDR позволяет второму экземпляру занять тот же порт.
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    parser = argparse.ArgumentParser(description='Кадр · локальная студия коротких видео')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--data', type=Path, default=ROOT / 'data')
    parser.add_argument('--import-manifest', type=Path)
    parser.add_argument('--released', type=Path)
    parser.add_argument('--import-only', action='store_true')
    args = parser.parse_args()
    server = None
    if not args.import_only:
        # Порт занимается до открытия базы: второй экземпляр не должен сбрасывать идущую передачу.
        try:
            server = KadrServer(('127.0.0.1', args.port), Handler)
        except OSError as error:
            print(f'Kadr: порт {args.port} занят ({error})', flush=True)
            sys.exit(3)
    studio = Studio(args.data)
    if args.import_manifest:
        count = studio.import_manifest(args.import_manifest, args.released)
        print(f'Imported: {count}', flush=True)
    if args.import_only:
        return
    server.studio = studio
    server.tiktok = TikTok(studio.store)
    studio.tiktok = server.tiktok
    server.state_lock = threading.Lock()
    server.pending = {}
    studio.watch()
    studio.autopilot()
    server.tiktok.watch(studio.stop)
    print(f'Kadr: http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        studio.stop.set()
        server.server_close()


if __name__ == '__main__':
    main()
