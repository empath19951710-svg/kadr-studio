import base64
import hashlib
import json
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


DATA = 'https://youtube.googleapis.com/youtube/v3'
UPLOAD = 'https://youtube.googleapis.com/upload/youtube/v3'
ANALYTICS = 'https://youtubeanalytics.googleapis.com/v2/reports'
TOKEN = 'https://oauth2.googleapis.com/token'
SCOPES = ' '.join(
    f'https://www.googleapis.com/auth/{name}'
    for name in ('youtube.readonly', 'youtube.upload', 'youtube.force-ssl', 'yt-analytics.readonly')
)
VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
CHANNEL_ID = re.compile(r'UC[A-Za-z0-9_-]{22}')
MICRO = re.compile(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?')


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def api_call(url, params=None, *, method='GET', body=None, headers=None, accepted=()):
    target = f'{url}?{urlencode(params)}' if params else url
    request = Request(target, data=body, headers=headers or {}, method=method)
    service = 'TikTok' if urlsplit(url).hostname == 'open.tiktokapis.com' else 'Google'
    try:
        response = build_opener(NoRedirect).open(request, timeout=30)
    except HTTPError as error:
        if error.code not in accepted:
            with error:
                body = error.read(32000)
            try:
                message = json.loads(body)['error']
                if isinstance(message, dict):
                    message = message.get('message') or message.get('status')
            except (ValueError, KeyError, TypeError):
                message = None
            raise APIError(error.code, f'{service} API ({error.code}) · {message or "запрос отклонён"}') from None
        response = error
    except (URLError, OSError):
        raise APIError(503, f'Нет связи с {service} API. Повторите после восстановления сети.') from None
    with response:
        payload = response.read(8 * 1024 * 1024)
        try:
            data = json.loads(payload) if payload else {}
        except ValueError:
            raise APIError(502, f'{service} вернул неожиданный ответ.') from None
        return response.code, response.headers, data


def now():
    return datetime.now(timezone.utc)


def instant(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Укажите часовой пояс.')
    return parsed.astimezone(timezone.utc)


def iso(value):
    return value.isoformat(timespec='seconds').replace('+00:00', 'Z')


def base64url(value):
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


def begin_login(client_id, redirect):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    args = {
        'client_id': client_id, 'redirect_uri': redirect, 'response_type': 'code',
        'scope': SCOPES, 'access_type': 'offline', 'prompt': 'consent select_account',
        'state': state, 'code_challenge': base64url(hashlib.sha256(verifier.encode()).digest()),
        'code_challenge_method': 'S256',
    }
    return state, verifier, 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode(args)


def duration_seconds(value):
    m = MICRO.fullmatch(value or '')
    if not m or not any(m.groups()):
        return None
    hours, minutes, seconds = (int(value or 0) for value in m.groups())
    return hours * 3600 + minutes * 60 + seconds


def validate_upload_url(url):
    parts = urlsplit(url or '')
    if (parts.scheme != 'https' or parts.netloc not in ('youtube.googleapis.com', 'www.googleapis.com')
            or parts.path.rstrip('/') != '/upload/youtube/v3/videos'):
        raise APIError(502, 'Google не вернул ожидаемый адрес передачи видео.')
    return url


class Google:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()

    def config(self):
        return self.store.get('google', {}, secret=True)

    def token_request(self, values):
        cfg = self.config()
        if not cfg.get('client_id'):
            raise APIError(401, 'Добавьте OAuth-клиент Google в настройках.')
        form = urlencode({**values, 'client_id': cfg['client_id'],
                          'client_secret': cfg.get('client_secret', '')}).encode()
        return api_call(TOKEN, method='POST', body=form,
                        headers={'Content-Type': 'application/x-www-form-urlencoded'})[2]

    def remember_token(self, result, old_refresh=None):
        if not result.get('access_token'):
            raise APIError(502, 'Google не выдал токен доступа.')
        saved = {
            'access_token': result['access_token'], 'refresh_token': result.get('refresh_token', old_refresh),
            'expires': time.time() + int(result.get('expires_in', 3600)),
        }
        self.store.set('token', saved, secret=True)
        return saved['access_token']

    def authenticate(self, code, verifier, redirect):
        result = self.token_request({'grant_type': 'authorization_code', 'code': code,
                                     'redirect_uri': redirect, 'code_verifier': verifier})
        token = result.get('access_token')
        if not token:
            raise APIError(502, 'Google не выдал токен доступа.')
        channels = self.channels(token)
        target = self.store.get('target')
        channel = next((row for row in channels if row['id'] == target), None)
        if not channel:
            raise APIError(403, 'Выбран другой канал YouTube. Войдите в канал из настроек.')
        with self.lock:
            self.remember_token(result)
            self.store.set('channel', channel)
        return channel

    def access_token(self):
        with self.lock:
            token = self.store.get('token', {}, secret=True)
            if token.get('access_token') and token.get('expires', 0) > time.time() + 90:
                return token['access_token']
            if not token.get('refresh_token'):
                raise APIError(401, 'Подключите канал YouTube в настройках.')
            try:
                result = self.token_request({'grant_type': 'refresh_token', 'refresh_token': token['refresh_token']})
            except APIError as error:
                if error.status in (400, 401):
                    raise APIError(401, 'Срок доступа Google истёк. Подключите канал заново.') from None
                raise
            return self.remember_token(result, token['refresh_token'])

    def data(self, resource, params, *, token=None, owner=False):
        cfg = self.config()
        if not token:
            if not owner and cfg.get('api_key'):
                params = {**params, 'key': cfg['api_key']}
            else:
                token = self.access_token()
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        return api_call(f'{DATA}/{resource}', params, headers=headers)[2]

    def channels(self, token=None):
        response = self.data('channels', {'part': 'snippet,contentDetails', 'mine': 'true', 'maxResults': 50},
                             token=token, owner=True)
        return [{'id': row['id'], 'name': row['snippet']['title'],
                 'uploads': row['contentDetails']['relatedPlaylists']['uploads']}
                for row in response.get('items', [])]

    def owned_channel(self):
        target = self.store.get('target')
        saved = self.store.get('channel', {})
        if saved.get('id') != target:
            raise APIError(401, 'Подключите выбранный канал YouTube.')
        return saved

    def videos(self, ids, owner=False):
        if not ids:
            return []
        return self.data('videos', {'part': 'snippet,statistics,contentDetails,status', 'id': ','.join(ids)},
                         owner=owner).get('items', [])

    def latest_videos(self):
        channel = self.owned_channel()
        response = self.data('playlistItems', {'part': 'contentDetails', 'maxResults': 30,
                                               'playlistId': channel['uploads']}, owner=True)
        ids = [row['contentDetails']['videoId'] for row in response.get('items', [])]
        result = {row['id']: row for row in self.videos(ids, owner=True)}
        return [result[id] for id in ids if id in result]

    def trends(self, topic, days, language):
        cutoff = now() - timedelta(days=days)
        params = {'part': 'snippet', 'type': 'video', 'q': topic, 'maxResults': 45, 'order': 'viewCount',
                  'videoDuration': 'short', 'publishedAfter': iso(cutoff), 'relevanceLanguage': language}
        search = self.data('search', params)
        ids = list(dict.fromkeys(item['id']['videoId'] for item in search.get('items', [])))
        videos = []
        for item in self.videos(ids):
            seconds = duration_seconds(item.get('contentDetails', {}).get('duration'))
            if not seconds or seconds > 180:
                continue
            row = item['snippet']
            stats = item.get('statistics', {})
            views = int(stats['viewCount']) if 'viewCount' in stats else None
            videos.append({'id': item['id'], 'title': row['title'], 'channel': row['channelTitle'],
                           'published': row['publishedAt'], 'duration': seconds, 'views': views,
                           'thumbnail': row.get('thumbnails', {}).get('medium', {}).get('url')})
        return sorted(videos, key=lambda row: row['views'] if row['views'] is not None else -1, reverse=True)

    def analytics(self, start, end, video=None, retention=False):
        self.owned_channel()
        if retention:
            params = {'metrics': 'audienceWatchRatio,relativeRetentionPerformance',
                      'dimensions': 'elapsedVideoTimeRatio', 'filters': f'video=={video}',
                      'sort': 'elapsedVideoTimeRatio'}
        elif video:
            params = {'metrics': 'views,engagedViews,averageViewDuration,averageViewPercentage',
                      'filters': f'video=={video}'}
        else:
            params = {'metrics': 'views,engagedViews,estimatedMinutesWatched,subscribersGained',
                      'dimensions': 'day', 'sort': 'day'}
        params.update({'ids': f"channel=={self.store.get('target')}", 'startDate': start, 'endDate': end})
        result = api_call(ANALYTICS, params, headers=self.auth())[2]
        return {'columns': [field['name'] for field in result.get('columnHeaders', [])],
                'rows': result.get('rows', [])}

    def auth(self):
        return {'Authorization': f'Bearer {self.access_token()}'}

    def open_upload(self, job, size):
        status = {'privacyStatus': 'private' if job['schedule'] else job['privacy'],
                  'selfDeclaredMadeForKids': bool(job['audience'])}
        if job['schedule']:
            status['publishAt'] = job['schedule']
        snippet = {'title': job['title'], 'description': job['description'],
                   'categoryId': '28', 'defaultLanguage': 'ru'}
        raw_tags = job.get('tags')
        tags = json.loads(raw_tags) if isinstance(raw_tags, str) else (raw_tags or [])
        if tags:
            snippet['tags'] = tags[:15]
        body = json.dumps({'snippet': snippet, 'status': status}).encode()
        headers = {**self.auth(), 'X-Upload-Content-Length': str(size),
                   'X-Upload-Content-Type': 'video/mp4', 'Content-Type': 'application/json; charset=utf-8'}
        _, response, _ = api_call(f'{UPLOAD}/videos', {
            'part': 'snippet,status', 'uploadType': 'resumable',
            'notifySubscribers': 'true' if job['notify'] else 'false',
        }, method='POST', headers=headers, body=body)
        return validate_upload_url(response.get('Location'))

    def transfer(self, session, size, offset=0, content=None):
        session = validate_upload_url(session)
        end = offset + len(content) - 1 if content else None
        position = f'{offset}-{end}' if content else '*'
        headers = {**self.auth(), 'Content-Range': f'bytes {position}/{size}',
                   'Content-Type': 'video/mp4'}
        code, result, payload = api_call(session, body=content or b'', headers=headers,
                                         method='PUT', accepted=(308,))
        if code in (200, 201) and VIDEO_ID.fullmatch(payload.get('id', '')):
            return size, payload
        if code == 308:
            received = result.get('Range', '')
            matched = re.fullmatch(r'bytes=0-(\d+)', received)
            return int(matched[1]) + 1 if matched else 0, None
        raise APIError(502, 'Google не подтвердил ни продолжение, ни завершение загрузки.')

    def thumbnail(self, video_id, cover):
        mime = 'image/png' if cover.suffix == '.png' else 'image/jpeg'
        return api_call(f'{UPLOAD}/thumbnails/set', {'videoId': video_id, 'uploadType': 'media'},
                        body=cover.read_bytes(), method='POST', headers={**self.auth(), 'Content-Type': mime})[2]
