"""Unified multi-platform publishers for Kadr Video Studio: youtube_en, vk (VK Clips), tiktok (Content Posting API v2).

All secrets stay DPAPI-encrypted inside Store settings.
Privacy guarantee for VK: wallpost=0 strictly — never posts to personal wall, feed, or stories!
"""
import json
import mimetypes
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from google_api import APIError, DATA, TOKEN, UPLOAD, api_call, instant, now

TARGETS = ('youtube_ru', 'youtube_en', 'vk', 'tiktok')
VK_DEFAULT_GROUP_ID = 0
VK_API_VERSION = '5.199'
TIKTOK_ROOT = 'https://open.tiktokapis.com/v2'


def _multipart_upload(url, field_name, file_path: Path, extra_fields=None, timeout=180):
    """Send a minimal RFC 7578 multipart/form-data POST using stdlib urllib."""
    boundary = f'----KadrBoundary{uuid.uuid4().hex}'
    parts = []
    for k, v in (extra_fields or {}).items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode('utf-8')
        )
    mime = mimetypes.guess_type(file_path.name)[0] or 'application/octet-stream'
    fbytes = file_path.read_bytes()
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{field_name}"; '
        f'filename="{file_path.name}"\r\nContent-Type: {mime}\r\n\r\n'.encode('utf-8')
    )
    parts.append(fbytes)
    parts.append(f'\r\n--{boundary}--\r\n'.encode('utf-8'))
    body = b''.join(parts)
    req = Request(
        url,
        data=body,
        headers={
            'Content-Type': f'multipart/form-data; boundary={boundary}',
            'Content-Length': str(len(body)),
        },
        method='POST',
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except HTTPError as exc:
        msg = exc.read().decode('utf-8', errors='replace')
        raise APIError(exc.code, f'Upload error ({exc.code}): {msg[:300]}') from None


# ── YouTube EN (secondary channel) ───────────────────────────────────────────

def import_youtube_en_token(store, token_path: str | Path, expected_channel_id: str | None = None) -> dict:
    """Import a secondary YouTube OAuth token JSON into Kadr's DPAPI-encrypted store."""
    p = Path(token_path)
    if not p.is_file():
        raise ValueError(f'Файл токена не найден: {p}')
    tok = json.loads(p.read_text(encoding='utf-8'))
    if not tok.get('refresh_token') and not tok.get('access_token'):
        raise ValueError('В JSON отсутствует refresh_token / access_token.')
    store.set('google-en-token', tok, secret=True)
    access = youtube_en_access_token(store)
    _, _, data = api_call(
        f'{DATA}/channels',
        {'part': 'id,snippet', 'mine': 'true'},
        headers={'Authorization': f'Bearer {access}'},
    )
    items = data.get('items') or []
    if not items:
        store.set('google-en-token', None, secret=True)
        raise APIError(403, 'Не найден YouTube-канал для указанного токена.')
    if expected_channel_id and items[0]['id'] != expected_channel_id:
        store.set('google-en-token', None, secret=True)
        raise APIError(403, f"Токен не соответствует каналу {expected_channel_id}, получен: {items[0]['id']}.")
    ch = {'id': items[0]['id'], 'title': items[0]['snippet']['title']}
    store.set('google-en-channel', ch)
    return ch


def youtube_en_access_token(store) -> str:
    cfg = store.get('google', {}, secret=True)
    tok = store.get('google-en-token', {}, secret=True)
    if not tok:
        raise APIError(401, 'YouTube EN не подключён.')
    if tok.get('access_token') and float(tok.get('expires_at', 0)) > time.time() + 60:
        return tok['access_token']
    if not tok.get('refresh_token') or not cfg.get('client_id'):
        raise APIError(401, 'Обновите токен YouTube EN.')
    form = urlencode({
        'refresh_token': tok['refresh_token'],
        'client_id': cfg['client_id'],
        'client_secret': cfg.get('client_secret', ''),
        'grant_type': 'refresh_token',
    }).encode()
    res = api_call(TOKEN, method='POST', body=form,
                   headers={'Content-Type': 'application/x-www-form-urlencoded'})[2]
    if not res.get('access_token'):
        raise APIError(401, 'Google не обновил токен YouTube EN.')
    tok['access_token'] = res['access_token']
    tok['expires_at'] = time.time() + int(res.get('expires_in', 3600)) - 60
    store.set('google-en-token', tok, secret=True)
    return tok['access_token']


def upload_youtube_en(store, job, video_path: Path, cover_path: Path | None = None) -> dict:
    token = youtube_en_access_token(store)
    expected = (store.get('google-en-channel') or {}).get('id')
    ch_data = api_call(
        f'{DATA}/channels',
        {'part': 'id', 'mine': 'true'},
        headers={'Authorization': f'Bearer {token}'},
    )[2]
    items = ch_data.get('items') or []
    if not items or (expected and items[0]['id'] != expected):
        raise APIError(403, 'SAFETY STOP: токен EN не соответствует подключённому каналу.')
    channel_id = items[0]['id']

    tags = json.loads(job['tags']) if job.get('tags') else []
    status = {
        'privacyStatus': job.get('privacy', 'public'),
        'selfDeclaredMadeForKids': bool(job.get('audience', False)),
    }
    if job.get('schedule') and instant(job['schedule']) > now():
        # Official YouTube API rule: scheduled videos require privacyStatus='private' + publishAt
        status['privacyStatus'] = 'private'
        status['publishAt'] = job['schedule']

    meta = {
        'snippet': {
            'title': job['title'],
            'description': job['description'],
            'tags': tags,
            'categoryId': '28',
            'defaultLanguage': 'en-US',
            'defaultAudioLanguage': 'en-US',
        },
        'status': status,
    }
    raw_video = video_path.read_bytes()
    meta_bytes = json.dumps(meta).encode('utf-8')
    init_req = Request(
        f'{UPLOAD}/videos?uploadType=resumable&part=snippet,status',
        data=meta_bytes,
        headers={
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json; charset=UTF-8',
            'X-Upload-Content-Length': str(len(raw_video)),
            'X-Upload-Content-Type': 'video/mp4',
        },
        method='POST',
    )
    with urlopen(init_req, timeout=60) as resp:
        upload_url = resp.headers.get('Location')
    if not upload_url:
        raise APIError(502, 'YouTube EN не вернул URL загрузки.')

    put_req = Request(
        upload_url,
        data=raw_video,
        headers={'Content-Type': 'video/mp4', 'Content-Length': str(len(raw_video))},
        method='PUT',
    )
    with urlopen(put_req, timeout=300) as resp:
        res = json.loads(resp.read())
    vid = res['id']

    if cover_path and cover_path.is_file():
        try:
            cbytes = cover_path.read_bytes()
            ctype = 'image/png' if cover_path.suffix.lower() == '.png' else 'image/jpeg'
            api_call(
                f'{UPLOAD}/thumbnails/set',
                {'videoId': vid, 'uploadType': 'media'},
                method='POST',
                body=cbytes,
                headers={'Authorization': f'Bearer {token}', 'Content-Type': ctype},
            )
        except APIError:
            pass

    return {
        'id': vid,
        'channel': channel_id,
        'remote_url': f'https://www.youtube.com/shorts/{vid}',
        'remote_state': res.get('status', {}).get('uploadStatus', 'uploaded'),
        'remote_privacy': res.get('status', {}).get('privacyStatus', status['privacyStatus']),
    }


# ── VK Clips / VK Video (community only, wallpost=0!) ───────────────────────

def configure_vk(store, token: str, group_id: int = VK_DEFAULT_GROUP_ID) -> dict:
    tok = (token or '').strip()
    gid = abs(int(group_id or VK_DEFAULT_GROUP_ID))
    if not gid:
        raise ValueError('Укажите числовой group_id сообщества VK.')
    if not tok or len(tok) < 20:
        raise ValueError('Укажите валидный токен сообщества/пользователя VK с правами video,groups.')
    # Verify token immediately via groups.getById (read-only)
    res = api_call(
        'https://api.vk.com/method/groups.getById',
        {'group_id': str(gid), 'access_token': tok, 'v': VK_API_VERSION},
    )[2]
    if 'error' in res:
        raise APIError(401, f"VK API: {res['error'].get('error_msg', 'ошибка токена')}")
    store.set('vk-config', {'token': tok, 'group_id': gid}, secret=True)
    name = (res.get('response', {}).get('groups') or [{}])[0].get('name', f'club{gid}')
    info = {'group_id': gid, 'name': name, 'url': f'https://vk.ru/club{gid}'}
    store.set('vk-account', info)
    return info


def upload_vk(store, job, video_path: Path) -> dict:
    cfg = store.get('vk-config', {}, secret=True)
    if not cfg.get('token'):
        raise APIError(401, 'VK не подключён: добавьте токен через POST /api/platforms/vk.')
    gid = abs(int(cfg.get('group_id', VK_DEFAULT_GROUP_ID)))
    name = f"{job['title']}".strip()[:128]
    desc = f"{job['description']}".strip()[:5000]
    params = {
        'group_id': str(gid),
        'name': name,
        'description': desc,
        'wallpost': '0',  # HARD RULE: NEVER post to personal wall/stories/feed!
        'is_private': '0' if job.get('privacy', 'public') == 'public' else '1',
        'access_token': cfg['token'],
        'v': VK_API_VERSION,
    }
    created = api_call('https://api.vk.com/method/video.save', method='POST',
                       body=urlencode(params).encode(),
                       headers={'Content-Type': 'application/x-www-form-urlencoded'})[2]
    if 'error' in created:
        raise APIError(422, f"VK video.save: {created['error'].get('error_msg', 'ошибка')}")
    resp = created.get('response') or {}
    upload_url = resp.get('upload_url')
    video_id = resp.get('video_id')
    if not upload_url:
        raise APIError(502, 'VK не вернул upload_url для видео.')
    up_res = _multipart_upload(upload_url, 'video_file', video_path, timeout=300)
    if 'error' in up_res:
        raise APIError(502, f"VK upload failed: {up_res['error']}")
    vid = video_id or up_res.get('video_id')
    url = f'https://vk.ru/video-{gid}_{vid}' if vid else f'https://vk.ru/club{gid}'
    return {
        'id': None,
        'channel': f'vk:{gid}',
        'remote_url': url,
        'remote_state': 'uploaded',
        'remote_privacy': job.get('privacy', 'public'),
    }


# ── TikTok Content Posting API v2 (Direct Post + Inbox draft fallback) ──────

def _tiktok_put_video(upload_url: str, video_path: Path):
    raw = video_path.read_bytes()
    put_req = Request(
        upload_url,
        data=raw,
        headers={
            'Content-Type': 'video/mp4',
            'Content-Length': str(len(raw)),
            'Content-Range': f'bytes 0-{len(raw) - 1}/{len(raw)}',
        },
        method='PUT',
    )
    with urlopen(put_req, timeout=300) as resp:
        resp.read()


def upload_tiktok(store, tiktok_client, job, video_path: Path) -> dict:
    tok_meta = store.get('tiktok-token', {}, secret=True)
    if not tok_meta.get('refresh_token') and not tok_meta.get('access_token'):
        raise APIError(401, 'TikTok не подключён.')
    scopes = set((tok_meta.get('scope') or '').replace(' ', '').split(',')) - {''}
    has_publish = 'video.publish' in scopes
    has_upload = 'video.upload' in scopes
    if scopes and not (has_publish or has_upload):
        raise APIError(403, 'TikTok подключён только для чтения (video.list). Переподключите с video.publish,video.upload.')

    token = tiktok_client.access()
    size = video_path.stat().st_size
    acct = store.get('tiktok-account') or {}
    source_info = {
        'source': 'FILE_UPLOAD',
        'video_size': size,
        'chunk_size': size,
        'total_chunk_count': 1,
    }
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json; charset=UTF-8'}

    # 1) Try Direct Post if video.publish is granted
    direct_err = None
    if has_publish:
        privacy_map = {
            'public': 'PUBLIC_TO_EVERYONE',
            'unlisted': 'MUTUAL_FOLLOW_FRIENDS',
            'private': 'SELF_ONLY',
        }
        title_caption = f"{job['title']}".strip()[:150]
        init_body = json.dumps({
            'post_info': {
                'title': title_caption,
                'privacy_level': privacy_map.get(job.get('privacy', 'public'), 'PUBLIC_TO_EVERYONE'),
                'disable_duet': False,
                'disable_comment': False,
                'disable_stitch': False,
            },
            'source_info': source_info,
        }).encode('utf-8')
        try:
            res = api_call(f'{TIKTOK_ROOT}/post/publish/video/init/', method='POST',
                           body=init_body, headers=headers)[2]
            err = res.get('error') or {}
            if err.get('code') == 'ok' and (res.get('data') or {}).get('upload_url'):
                data = res['data']
                _tiktok_put_video(data['upload_url'], video_path)
                return {
                    'id': None,
                    'channel': f"tiktok:{acct.get('name', 'creator')}",
                    'remote_url': f"tiktok://publish/{data.get('publish_id')}",
                    'remote_state': 'processing',
                    'remote_privacy': job.get('privacy', 'public'),
                }
            direct_err = err.get('message') or err.get('code') or 'ошибка Direct Post'
        except APIError as exc:
            direct_err = str(exc)
            if exc.status not in (403, 422):
                raise

    # 2) Automatic fallback to TikTok Inbox (Drafts) via video.upload (works on PUBLIC accounts without audit!)
    if has_upload:
        inbox_body = json.dumps({'source_info': source_info}).encode('utf-8')
        res = api_call(f'{TIKTOK_ROOT}/post/publish/inbox/video/init/', method='POST',
                       body=inbox_body, headers=headers)[2]
        err = res.get('error') or {}
        if err.get('code') != 'ok':
            raise APIError(422, f"TikTok inbox init: {err.get('message') or err.get('code') or 'ошибка'}")
        data = res.get('data') or {}
        if not data.get('upload_url'):
            raise APIError(502, 'TikTok inbox не вернул upload_url.')
        _tiktok_put_video(data['upload_url'], video_path)
        return {
            'id': None,
            'channel': f"tiktok:{acct.get('name', 'creator')}",
            'remote_url': f"tiktok://inbox/{data.get('publish_id')}",
            'remote_state': 'inbox_draft',
            'remote_privacy': 'draft',
        }

    raise APIError(
        403,
        f"TikTok Direct Post отклонён ({direct_err}). Переподключите TikTok в Кадре с правом video.upload "
        f"(авто-отправка в черновики TikTok работает и на публичном аккаунте), либо пройдите аудит / сделайте аккаунт приватным.",
    )


def tiktok_creator_info(store, tiktok_client) -> dict:
    tok_meta = store.get('tiktok-token', {}, secret=True)
    if not tok_meta.get('refresh_token') and not tok_meta.get('access_token'):
        raise APIError(401, 'TikTok не подключён.')
    scopes = set((tok_meta.get('scope') or '').replace(' ', '').split(',')) - {''}
    token = tiktok_client.access()
    res = api_call(
        f'{TIKTOK_ROOT}/post/publish/creator_info/query/',
        method='POST',
        body=b'{}',
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json; charset=UTF-8'},
    )[2]
    err = res.get('error') or {}
    if err.get('code') != 'ok':
        raise APIError(422, f"TikTok creator_info: {err.get('message') or err.get('code') or 'ошибка'}")
    d = res.get('data') or {}
    return {
        'creator_nickname': d.get('creator_nickname') or '',
        'creator_username': d.get('creator_username') or '',
        'creator_avatar_url': d.get('creator_avatar_url') or '',
        'privacy_level_options': list(d.get('privacy_level_options') or []),
        'comment_disabled': bool(d.get('comment_disabled', False)),
        'duet_disabled': bool(d.get('duet_disabled', False)),
        'stitch_disabled': bool(d.get('stitch_disabled', False)),
        'max_video_post_duration_sec': int(d.get('max_video_post_duration_sec') or 0),
        'can_publish': 'video.publish' in scopes,
        'can_inbox': 'video.upload' in scopes,
    }


def publish_tiktok_explicit(store, tiktok_client, job, video_path: Path, opts: dict) -> dict:
    if not opts.get('approve'):
        raise ValueError('Подтвердите отправку в TikTok.')
    if not opts.get('music_confirmed'):
        raise ValueError('Подтвердите согласие с TikTok Music Usage Confirmation.')

    mode = opts.get('mode', 'direct')
    if mode not in ('direct', 'inbox'):
        raise ValueError('Неверный режим отправки TikTok.')

    tok_meta = store.get('tiktok-token', {}, secret=True)
    scopes = set((tok_meta.get('scope') or '').replace(' ', '').split(',')) - {''}
    acct = store.get('tiktok-account') or {}
    size = video_path.stat().st_size
    source_info = {
        'source': 'FILE_UPLOAD',
        'video_size': size,
        'chunk_size': size,
        'total_chunk_count': 1,
    }
    token = tiktok_client.access()
    headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json; charset=UTF-8'}

    if mode == 'inbox':
        if 'video.upload' not in scopes:
            raise APIError(403, 'Нужно право video.upload. Переподключите TikTok в настройках.')
        res = api_call(f'{TIKTOK_ROOT}/post/publish/inbox/video/init/', method='POST',
                       body=json.dumps({'source_info': source_info}).encode('utf-8'), headers=headers)[2]
        err = res.get('error') or {}
        if err.get('code') != 'ok' or not (res.get('data') or {}).get('upload_url'):
            raise APIError(422, f"TikTok inbox init: {err.get('message') or err.get('code') or 'ошибка'}")
        data = res['data']
        _tiktok_put_video(data['upload_url'], video_path)
        return {
            'id': None,
            'channel': f"tiktok:{acct.get('name', 'creator')}",
            'remote_url': f"tiktok://inbox/{data.get('publish_id')}",
            'remote_state': 'inbox_draft',
            'remote_privacy': 'draft',
            'publish_id': data.get('publish_id'),
        }

    # Direct Post mode — strictly enforces TikTok Content Sharing Guidelines
    if 'video.publish' not in scopes:
        raise APIError(403, 'Нужно право video.publish. Переподключите TikTok в настройках.')

    info = tiktok_creator_info(store, tiktok_client)
    privacy = (opts.get('privacy_level') or '').strip()
    if not privacy or privacy not in info['privacy_level_options']:
        raise ValueError('Выберите видимость ролика из списка (значение по умолчанию запрещено правилами TikTok).')

    brand_organic = bool(opts.get('brand_organic')) if opts.get('commercial_disclosure') else False
    brand_content = bool(opts.get('brand_content')) if opts.get('commercial_disclosure') else False
    if opts.get('commercial_disclosure') and not (brand_organic or brand_content):
        raise ValueError('При включённом коммерческом раскрытии выберите «Ваш бренд» или «Брендированный контент».')
    if brand_content and privacy == 'SELF_ONLY':
        raise ValueError('Брендированный контент не может иметь видимость «Только я» (SELF_ONLY).')

    title = (opts.get('title') if opts.get('title') is not None else job.get('title') or '').strip()[:2200]
    post_info = {
        'title': title,
        'privacy_level': privacy,
        'disable_comment': True if info['comment_disabled'] else bool(opts.get('disable_comment', False)),
        'disable_duet': True if info['duet_disabled'] else bool(opts.get('disable_duet', False)),
        'disable_stitch': True if info['stitch_disabled'] else bool(opts.get('disable_stitch', False)),
        'brand_content_toggle': brand_content,
        'brand_organic_toggle': brand_organic,
    }
    res = api_call(f'{TIKTOK_ROOT}/post/publish/video/init/', method='POST',
                   body=json.dumps({'post_info': post_info, 'source_info': source_info}).encode('utf-8'),
                   headers=headers)[2]
    err = res.get('error') or {}
    if err.get('code') != 'ok' or not (res.get('data') or {}).get('upload_url'):
        raise APIError(403 if err.get('code') == 'unaudited_client_can_only_post_to_private_accounts' else 422,
                       f"TikTok Direct Post ({err.get('code')}): {err.get('message') or 'ошибка'}")
    data = res['data']
    _tiktok_put_video(data['upload_url'], video_path)
    return {
        'id': None,
        'channel': f"tiktok:{acct.get('name', 'creator')}",
        'remote_url': f"tiktok://publish/{data.get('publish_id')}",
        'remote_state': 'processing',
        'remote_privacy': privacy,
        'publish_id': data.get('publish_id'),
    }


def platforms_status(store, google_client, tiktok_client) -> dict:
    # RU YouTube
    ru_ok = False
    ru_reason = 'not connected'
    try:
        ch = google_client.owned_channel()
        ru_ok = True
        ru_reason = f"{ch.get('title', 'ФизСпор')} ({ch['id']})"
    except Exception as exc:
        ru_reason = str(exc)

    # EN YouTube
    en_acct = store.get('google-en-channel')
    en_tok = bool(store.get('google-en-token', {}, secret=True).get('refresh_token'))
    en_ok = bool(en_tok and en_acct)

    # VK
    vk_acct = store.get('vk-account')
    vk_tok = bool(store.get('vk-config', {}, secret=True).get('token'))
    vk_ok = bool(vk_tok and vk_acct)

    # TikTok
    tt_tok = store.get('tiktok-token', {}, secret=True)
    tt_acct = store.get('tiktok-account')
    tt_scopes = set((tt_tok.get('scope') or '').replace(' ', '').split(',')) - {''}
    tt_can_publish = 'video.publish' in tt_scopes
    tt_can_upload = 'video.upload' in tt_scopes

    return {
        'youtube_ru': {'ready': ru_ok, 'detail': ru_reason},
        'youtube_en': {
            'ready': en_ok,
            'detail': f"{en_acct['title']} ({en_acct['id']})" if en_ok else 'Import secondary YouTube OAuth token JSON',
        },
        'vk': {
            'ready': vk_ok,
            'detail': f"{vk_acct['name']} (club{vk_acct['group_id']}, video.save, wallpost=0)" if vk_ok else 'Needs VK token (POST /api/platforms/vk)',
        },
        'tiktok': {
            'ready': tt_can_publish or tt_can_upload,
            'connected_readonly': bool(tt_acct),
            'has_inbox_fallback': tt_can_upload,
            'detail': (
                f"@{tt_acct.get('name', 'creator')} (publish + inbox OK)"
                if (tt_can_publish and tt_can_upload) else
                f"@{tt_acct.get('name', 'creator')} (inbox draft OK)"
                if tt_can_upload else
                f"@{tt_acct.get('name', 'creator')} (Direct Post only; re-auth for video.upload inbox)"
                if tt_can_publish else
                f"@{tt_acct.get('name', 'creator')} (read-only)" if tt_acct else 'Not connected'
            ),
        },
    }


def dispatch_upload(target: str, store, tiktok_client, job, video_path: Path, cover_path: Path | None = None) -> dict:
    if target == 'youtube_en':
        return upload_youtube_en(store, job, video_path, cover_path)
    if target == 'vk':
        return upload_vk(store, job, video_path)
    if target == 'tiktok':
        return upload_tiktok(store, tiktok_client, job, video_path)
    raise APIError(400, f'Неизвестная целевая площадка: {target}')
