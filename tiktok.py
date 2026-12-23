import csv
import hashlib
import io
import json
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from google_api import APIError, api_call, instant, iso, now


ROOT = 'https://open.tiktokapis.com/v2'
FIELDS = ('id,title,video_description,create_time,duration,share_url,'
          'view_count,like_count,comment_count,share_count')
TT_ID = re.compile(r'\d{10,25}')
METRICS = ('views', 'likes', 'comments', 'shares', 'avg_watch', 'completion')


class TikTok:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        with store.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS tiktok_samples (
                    source TEXT NOT NULL, account TEXT NOT NULL, video TEXT NOT NULL, checked TEXT NOT NULL,
                    title TEXT, published TEXT, duration INTEGER, url TEXT, views INTEGER, likes INTEGER,
                    comments INTEGER, shares INTEGER, avg_watch REAL, completion REAL,
                    PRIMARY KEY (source, account, video, checked)
                );
            ''')

    def config(self):
        return self.store.get('tiktok-config', {}, secret=True)

    def status(self):
        return {'configured': bool(self.config().get('key')), 'account': self.store.get('tiktok-account')}

    def configure(self, data):
        key, secret = data.get('key', '').strip(), data.get('secret', '').strip()
        if not (key and secret and len(key) <= 150 and len(secret) <= 250):
            raise ValueError('Укажите Client key и Client secret приложения TikTok.')
        with self.lock:
            self.store.set('tiktok-config', {'key': key, 'secret': secret}, secret=True)
            self.store.set('tiktok-token', None, secret=True)
            self.store.set('tiktok-account', None)
        return self.status()

    def begin(self, callback):
        cfg = self.config()
        if not cfg.get('key'):
            raise APIError(401, 'Добавьте ключи приложения TikTok.')
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        scopes = 'user.info.basic,video.list,video.publish,video.upload' if self.store.get('tiktok-publish-enabled', False) else 'user.info.basic,video.list'
        args = {'client_key': cfg['key'], 'response_type': 'code', 'scope': scopes,
                'redirect_uri': callback, 'state': state,
                'code_challenge': hashlib.sha256(verifier.encode()).hexdigest(), 'code_challenge_method': 'S256'}
        return state, verifier, 'https://www.tiktok.com/v2/auth/authorize/?' + urlencode(args)

    def request_token(self, data):
        cfg = self.config()
        form = urlencode({**data, 'client_key': cfg['key'], 'client_secret': cfg['secret']}).encode()
        result = api_call(f'{ROOT}/oauth/token/', method='POST', body=form,
                          headers={'Content-Type': 'application/x-www-form-urlencoded'})[2]
        if not result.get('access_token'):
            raise APIError(401, 'TikTok не выдал токен. Проверьте конфигурацию и доступ к video.list.')
        return result

    def remember(self, result, old_refresh=None):
        old_tok = self.store.get('tiktok-token', {}, secret=True)
        self.store.set('tiktok-token', {'access_token': result['access_token'],
                       'refresh_token': result.get('refresh_token', old_refresh),
                       'scope': result.get('scope') or old_tok.get('scope', ''),
                       'expires': time.time() + int(result.get('expires_in', 3600))}, secret=True)
        return result['access_token']

    def access(self):
        with self.lock:
            token = self.store.get('tiktok-token', {}, secret=True)
            if token.get('access_token') and token.get('expires', 0) > time.time() + 90:
                return token['access_token']
            if not token.get('refresh_token'):
                raise APIError(401, 'Подключите TikTok в настройках.')
            result = self.request_token({'grant_type': 'refresh_token', 'refresh_token': token['refresh_token']})
            return self.remember(result, token['refresh_token'])

    def endpoint(self, path, fields, token, body=None):
        response = api_call(f'{ROOT}/{path}/', {'fields': fields}, method='POST' if body else 'GET',
                            body=json.dumps(body).encode() if body else None, headers={
             'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'})[2]
        error = response.get('error', {})
        if error.get('code') != 'ok':
            raise APIError(422, 'TikTok не вернул данные: ' + (error.get('message') or error.get('code') or 'неизвестная ошибка'))
        return response.get('data', {})

    def complete(self, code, verifier, redirect):
        with self.lock:
            result = self.request_token({'grant_type': 'authorization_code', 'code': code,
                                         'redirect_uri': redirect, 'code_verifier': verifier})
            if 'video.list' not in result.get('scope', '').split(','):
                raise APIError(403, 'Подтвердите доступ к списку роликов TikTok.')
            data = self.endpoint('user/info', 'open_id,display_name', result['access_token'])
            profile = data.get('user', {})
            if not profile.get('open_id'):
                raise APIError(502, 'TikTok не подтвердил профиль.')
            self.remember(result)
            self.store.set('tiktok-account', {'id': profile['open_id'], 'name': profile.get('display_name')})

    def store_rows(self, rows):
        with self.store.connect() as db:
            db.executemany('INSERT OR REPLACE INTO tiktok_samples VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', rows)

    def collect(self):
        account = self.store.get('tiktok-account')
        if not account:
            raise APIError(401, 'Подключите TikTok в настройках.')
        token = self.access()
        result = self.endpoint('video/list', FIELDS, token, {'max_count': 20})
        checked = iso(now())
        rows = []
        for item in result.get('videos', []):
            if not TT_ID.fullmatch(item.get('id', '')):
                continue
            timestamp = item.get('create_time')
            published = iso(datetime.fromtimestamp(timestamp, timezone.utc)) if timestamp else None
            url = item.get('share_url', '')
            rows.append(('api', account['id'], item['id'], checked,
                         item.get('title') or item.get('video_description'), published, item.get('duration'),
                         url if url.startswith('https://www.tiktok.com/') else None,
                         *(item.get(f'{name}_count') for name in ('view', 'like', 'comment', 'share')), None, None))
        self.store_rows(rows)
        return {'count': len(rows), 'checked': checked, 'hasMore': bool(result.get('has_more'))}

    def latest(self):
        account = (self.store.get('tiktok-account') or {}).get('id', '')
        return self.store.rows('''
            SELECT s.* FROM tiktok_samples s
            WHERE (s.source='csv' OR s.account=?)
              AND s.checked=(SELECT MAX(t.checked) FROM tiktok_samples t
                             WHERE t.source=s.source AND t.account=s.account AND t.video=s.video)
            ORDER BY s.checked DESC, COALESCE(s.published,'') DESC
        ''', (account,))

    def history(self):
        account = (self.store.get('tiktok-account') or {}).get('id', '')
        return self.store.rows('SELECT source,video,checked,views,likes,comments,shares,avg_watch,completion '
                               "FROM tiktok_samples WHERE source='csv' OR account=? ORDER BY checked DESC",
                               (account,))

    def watch(self, stop):
        def loop():
            while not stop.is_set():
                if self.store.get('tiktok-account'):
                    try:
                        self.collect()
                    except (APIError, ValueError, OSError):
                        pass
                stop.wait(3600)
        threading.Thread(target=loop, daemon=True).start()

    def import_csv(self, content, checked):
        checked = iso(instant(checked)) if checked else iso(now())
        try:
            dialect = csv.Sniffer().sniff(content[:5000], delimiters=',;\t')
        except csv.Error:
            dialect = 'excel'
        reader = csv.DictReader(io.StringIO(content), dialect=dialect)
        required = {'video_id', 'views'}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError('В CSV нужны столбцы video_id и views. Используйте шаблон в приложении.')
        rows = []
        for index, row in enumerate(reader, 2):
            key = row.get('video_id', '').strip()
            if not TT_ID.fullmatch(key):
                raise ValueError(f'Некорректный ID видео в строке {index}.')
            cells = []
            for name in METRICS:
                raw = (row.get(name) or '').strip().replace(',', '.').removesuffix('%')
                if not raw:
                    cells.append(None)
                    continue
                try:
                    value = float(raw) if name in ('avg_watch', 'completion') else int(raw)
                except ValueError:
                    raise ValueError(f'Некорректное значение {name} в строке {index}.') from None
                if not 0 <= value < 10**15 or (name == 'completion' and value > 100):
                    raise ValueError(f'Значение {name} вне диапазона в строке {index}.')
                cells.append(value)
            if cells[0] is None:
                raise ValueError(f'В строке {index} отсутствует число просмотров.')
            rows.append(('csv', '', key, checked, (row.get('title') or '')[:180], None, None, None, *cells))
        if not rows or len(rows) > 5000:
            raise ValueError('В CSV должно быть от 1 до 5000 строк с метриками.')
        self.store_rows(rows)
        return {'count': len(rows), 'checked': checked}
