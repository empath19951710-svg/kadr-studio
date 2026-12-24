import hashlib
import json
import os
import shutil
import threading
import uuid
from datetime import timedelta
from pathlib import Path

from google_api import APIError, CHANNEL_ID, VIDEO_ID, Google, duration_seconds, instant, iso, now
from platforms import TARGETS, dispatch_upload, platforms_status
from preflight import preflight_job, validate_qc_report
from storage import Store


DEFAULT_CHANNEL = ''
MAX_VIDEO = 768 * 1024 * 1024
MAX_COVER = 2 * 1024 * 1024
CHUNK = 4 * 1024 * 1024
JOB_ID = r'[0-9a-f]{32}'
SETTINGS = ('title', 'description', 'privacy', 'audience', 'notify', 'schedule', 'tags', 'target')
AUTO_LEAD = timedelta(minutes=10)
AUTO_LIMIT = 8
AUTO_INTERVAL = 30
LOG_LIMIT = 1024 * 1024


def video_summary(row):
    snippet = row.get('snippet', {})
    status = row.get('status', {})
    stats = row.get('statistics', {})

    def metric(name):
        return int(stats[name]) if name in stats else None

    return {
        'id': row['id'], 'title': snippet.get('title'), 'published': snippet.get('publishedAt'),
        'channel': snippet.get('channelId'), 'privacy': status.get('privacyStatus'),
        'uploadState': status.get('uploadStatus'), 'scheduled': status.get('publishAt'),
        'audience': status.get('selfDeclaredMadeForKids'), 'views': metric('viewCount'),
        'likes': metric('likeCount'), 'comments': metric('commentCount'),
        'duration': duration_seconds(row.get('contentDetails', {}).get('duration')),
        'thumbnail': snippet.get('thumbnails', {}).get('medium', {}).get('url'),
    }


def parse_job(data):
    title = str(data.get('title', '')).strip()
    description = str(data.get('description', '')).strip()
    privacy = data.get('privacy', 'public')
    if not title or len(title) > 100 or any(symbol in title for symbol in '<>'):
        raise ValueError('Укажите заголовок длиной от 1 до 100 символов без знаков < и >.')
    if len(description.encode()) > 5000 or any(symbol in description for symbol in '<>'):
        raise ValueError('Описание должно занимать до 5000 байт и не содержать знаков < и >.')
    if privacy not in ('public', 'private', 'unlisted'):
        raise ValueError('Укажите видимость ролика.')
    if not isinstance(data.get('audience', False), bool) or not isinstance(data.get('notify', True), bool):
        raise ValueError('Укажите аудиторию и настройку уведомлений.')
    schedule = iso(instant(data['schedule'])) if data.get('schedule') else None
    if schedule and privacy != 'public':
        raise ValueError('Расписание доступно для будущей открытой публикации.')
    raw_tags = data.get('tags')
    tags = None
    if raw_tags is not None:
        if not isinstance(raw_tags, list) or any(not isinstance(item, str) for item in raw_tags):
            raise ValueError('Теги должны быть массивом строк.')
        cleaned = [item.strip() for item in raw_tags if item.strip()]
        if len(cleaned) > 15 or any('<' in item or '>' in item for item in cleaned) or sum(len(item) for item in cleaned) > 450:
            raise ValueError('Список тегов превышает ограничения YouTube.')
        tags = json.dumps(cleaned, ensure_ascii=False) if cleaned else None
    target = str(data.get('target', 'youtube_ru') or 'youtube_ru').strip()
    if target not in TARGETS:
        raise ValueError(f'Неизвестная площадка target={target}. Допустимо: {", ".join(TARGETS)}.')
    return dict(zip(SETTINGS, (title, description, privacy, int(data.get('audience', False)),
                               int(data.get('notify', True)), schedule, tags, target)))


def valid_asset(prefix, kind):
    if kind == 'video':
        if prefix[4:8] != b'ftyp':
            raise ValueError('Выберите файл MP4.')
        return '.mp4'
    if prefix.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if prefix.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    raise ValueError('Выберите JPG или PNG.')


class Studio:
    def __init__(self, path):
        self.store = Store(path)
        if self.store.get('target') is None:
            self.store.set('target', DEFAULT_CHANNEL)
        self.google = Google(self.store)
        self.tiktok = None
        self.lock = threading.RLock()
        self.worker = None
        # Передача уже была одобрена: автопилот продолжит её с сохранённой позиции.
        self.store.execute("UPDATE jobs SET state='retryable',auto=1,auto_next=NULL,message=? WHERE state='sending'",
                           ('Приложение было закрыто. Автопилот продолжит передачу с сохранённой позиции.',))
        self.stop = threading.Event()
        self.started = iso(now())
        self.autopilot_status = {'checked': None, 'result': 'idle', 'job': None}

    def log(self, message):
        path = self.store.path / 'autopilot.log'
        try:
            if path.is_file() and path.stat().st_size > LOG_LIMIT:
                path.replace(path.with_suffix('.log.1'))
            with path.open('a', encoding='utf-8') as stream:
                stream.write(f'{iso(now())} {message}\n')
        except OSError:
            pass

    def arm(self, id, data):
        enabled = data.get('auto')
        if not isinstance(enabled, bool):
            raise ValueError('Укажите auto: true или false.')
        with self.lock:
            job = self.store.job(id)
            if not job:
                raise APIError(404, 'Черновик не найден.')
            if enabled:
                if job['state'] not in ('draft', 'retryable'):
                    raise APIError(409, 'Автопубликация доступна для черновика или прерванной передачи.')
                if not job['video']:
                    raise ValueError('Прикрепите MP4 перед автопубликацией.')
                if job['schedule'] and instant(job['schedule']) <= now() + AUTO_LEAD:
                    raise ValueError('Время выпуска должно быть минимум через 10 минут.')
                pf = preflight_job(job, media_dir=self.store.media)
                hard_errors = [e for e in pf['errors'] if e.startswith('competitor_boilerplate:')]
                if hard_errors:
                    raise ValueError(hard_errors[0])
            with self.store.connect() as db:
                self.store.update_job(db, id, {'auto': int(enabled), 'auto_attempts': 0, 'auto_next': None})
        self.log(f'{id} автопубликация {"включена" if enabled else "выключена"}')
        return self.redact(self.store.job(id))

    def disarm(self, job, message):
        with self.store.connect() as db:
            self.store.update_job(db, job['id'], {'auto': 0, 'message': message})
        self.log(f'{job["id"]} остановлено: {message}')

    def autopilot_step(self):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return 'busy'
        moment = now()
        rows = self.store.rows(
            "SELECT * FROM jobs WHERE auto=1 AND state IN ('draft','retryable') AND video IS NOT NULL "
            "AND (auto_next IS NULL OR auto_next<=?) ORDER BY COALESCE(schedule,'9999'), updated", (iso(moment),))
        for job in rows:
            target = job.get('target') or 'youtube_ru'
            if target == 'tiktok':
                # TikTok does not accept future publishAt: Kadr holds it until slot time.
                if job['schedule'] and instant(job['schedule']) > moment:
                    continue
            elif target == 'vk':
                # VK uploads immediately into server-side community postponed queue (owner_id=-gid, from_group=1).
                pass
            elif job['schedule'] and instant(job['schedule']) <= moment + AUTO_LEAD:
                self.disarm(job, 'Автопубликация остановлена: до выпуска меньше 10 минут. Назначьте новое время.')
                continue
            if job['auto_attempts'] >= AUTO_LIMIT:
                self.disarm(job, f'Автопубликация остановлена после {AUTO_LIMIT} попыток. {job["message"] or ""}'.strip())
                continue
            if target != 'youtube_ru':
                st = platforms_status(self.store, self.google, self.tiktok).get(target, {})
                if not st.get('ready'):
                    continue
                attempt = job['auto_attempts'] + 1
                delay = timedelta(minutes=min(120, 2 ** attempt))
                with self.store.connect() as db:
                    self.store.update_job(db, job['id'], {'state': 'sending', 'auto_attempts': attempt,
                                                          'auto_next': iso(moment + delay), 'message': None})
                self.worker = threading.Thread(target=self._upload_external, args=(job['id'],), daemon=True)
                self.worker.start()
                self.log(f'{job["id"]} [{target}] попытка {attempt}: передача «{job["title"]}» начата')
                return f'started {target} {job["id"]}'
            try:
                channel = self.google.owned_channel()
            except APIError as error:
                return f'offline: {error}'
            attempt = job['auto_attempts'] + 1
            delay = timedelta(minutes=min(120, 2 ** attempt))
            with self.store.connect() as db:
                self.store.update_job(db, job['id'], {'auto_attempts': attempt, 'auto_next': iso(moment + delay)})
            try:
                self.begin_upload(job['id'], {'approve': True, 'version': job['version'], 'channel': channel['id']})
            except APIError as error:
                with self.store.connect() as db:
                    self.store.update_job(db, job['id'], {'message': str(error)})
                self.log(f'{job["id"]} попытка {attempt} не началась: {error}')
                if error.status in (400, 403, 404):
                    self.disarm(job, f'Автопубликация остановлена: {error}')
                return 'error'
            except ValueError as error:
                self.disarm(job, f'Автопубликация остановлена: {error}')
                continue
            self.log(f'{job["id"]} попытка {attempt}: передача «{job["title"]}» начата')
            return f'started {job["id"]}'
        return 'idle'

    def autopilot(self):
        def loop():
            while not self.stop.is_set():
                try:
                    result = self.autopilot_step()
                except Exception as error:  # поток автопилота не должен падать
                    result = f'error: {type(error).__name__}: {error}'
                    self.log(result)
                self.autopilot_status = {'checked': iso(now()), 'result': result}
                self.stop.wait(AUTO_INTERVAL)
        threading.Thread(target=loop, daemon=True, name='kadr-autopilot').start()

    def views(self):
        jobs = self.store.rows('SELECT * FROM jobs ORDER BY updated DESC, rowid DESC')
        return [self.redact(job) for job in jobs]

    def redact(self, job):
        result = {key: value for key, value in job.items() if key not in ('session', 'source')}
        result['tags'] = json.loads(job['tags']) if job.get('tags') else []
        qc_parsed = None
        if job.get('qc_report'):
            try:
                qc_parsed = validate_qc_report(job['qc_report'])
            except (ValueError, TypeError, json.JSONDecodeError):
                qc_parsed = None
        result['qc_report'] = qc_parsed
        result['qc_status'] = qc_parsed['status'] if qc_parsed else None
        for kind in ('video', 'cover'):
            result[kind] = bool(job[kind])
        cutoff = instant(job['published']) + timedelta(hours=24) if job.get('published') else None
        if job.get('youtube_id'):
            first = self.store.one('SELECT * FROM snapshots WHERE video_id=? ORDER BY checked DESC LIMIT 1',
                                   (job['youtube_id'],))
            result['latest'] = first
        if cutoff:
            result['cutoff'] = iso(cutoff)
            sample = self.store.one(
                'SELECT * FROM snapshots WHERE video_id=? AND checked BETWEEN ? AND ? '
                'ORDER BY ABS(julianday(checked)-julianday(?)) LIMIT 1',
                (job['youtube_id'], iso(cutoff - timedelta(minutes=5)), iso(cutoff + timedelta(minutes=5)), iso(cutoff)))
            result['firstDay'] = sample
        return result

    def draft(self, data, id=None):
        fields = parse_job(data)
        with self.lock:
            if id:
                job = self.store.job(id)
                if not job or job['state'] != 'draft':
                    raise ValueError('Редактировать можно только локальный черновик.')
                if data.get('version') != job['version']:
                    raise ValueError('Сначала обновите черновик. Его уже изменили.')
                fields['version'] = job['version'] + 1
                with self.store.connect() as db:
                    self.store.update_job(db, id, fields)
            else:
                id = uuid.uuid4().hex
                self.store.execute('INSERT INTO jobs(id,title,description,privacy,audience,notify,schedule,tags,target) '
                                   'VALUES(?,?,?,?,?,?,?,?,?)', (id, *fields.values()))
        return self.redact(self.store.job(id))

    def delete_draft(self, id):
        with self.lock:
            job = self.store.job(id)
            if not job:
                raise APIError(404, 'Черновик не найден.')
            if job['state'] != 'draft':
                raise APIError(409, 'Удалить можно только локальный черновик, который ещё не отправлялся.')
            for kind in ('video', 'cover'):
                name = job.get(kind)
                if name:
                    file = self.store.media / name
                    try:
                        if file.is_file():
                            file.unlink()
                    except OSError:
                        pass
            self.store.execute('DELETE FROM jobs WHERE id=?', (id,))
        from cover_frames import cleanup_frames
        cleanup_frames(self.store.media, id)
        (self.store.media / f'{id}.qc_report.json').unlink(missing_ok=True)
        return {'deleted': True, 'id': id}

    def attach_qc(self, id, data):
        normalized = validate_qc_report(data)
        encoded = json.dumps(normalized, ensure_ascii=False)
        with self.lock:
            job = self.store.job(id)
            if not job:
                raise APIError(404, 'Черновик не найден.')
            if job['state'] not in ('draft', 'retryable', 'review'):
                raise APIError(409, 'Отчёт ОТК можно прикрепить только до завершения публикации.')
            with self.store.connect() as db:
                self.store.update_job(db, id, {'qc_report': encoded})
            updated = self.store.job(id)
        self.log(f'{id} QC report attached: {normalized["status"]}')
        return {'job': self.redact(updated), 'qc': normalized}

    def set_cover_from_frame(self, id, index):
        from cover_frames import copy_frame_to_cover
        with self.lock:
            job = self.store.job(id)
            if not job:
                raise APIError(404, 'Черновик не найден.')
            if job['state'] != 'draft':
                raise APIError(409, 'Обложку можно менять только в черновике.')
            if not job.get('video'):
                raise ValueError('У черновика нет прикреплённого MP4.')
            try:
                new_cover = copy_frame_to_cover(self.store.media, id, int(index))
            except FileNotFoundError as exc:
                raise APIError(404, str(exc))
            with self.store.connect() as db:
                self.store.update_job(db, id, {'cover': new_cover, 'version': job['version'] + 1})
            old_cover = job.get('cover')
        if old_cover:
            (self.store.media / old_cover).unlink(missing_ok=True)
        return self.redact(self.store.job(id))

    def _clone_media_file(self, src_name, new_job_id):
        src = self.store.media / src_name
        if not src.is_file() or src.stat().st_size == 0:
            raise ValueError('Исходный медиафайл отсутствует или пуст на диске.')
        dst_name = f'{new_job_id}-{uuid.uuid4().hex}{src.suffix}'
        dst = self.store.media / dst_name
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
        return dst_name

    def crosspost(self, source_id, data):
        raw_targets = data.get('targets')
        if not isinstance(raw_targets, list) or not raw_targets:
            raise ValueError('Выберите хотя бы одну площадку для кросс-поста.')
        schedule_mode = str(data.get('schedule_mode') or 'stagger').strip()
        if schedule_mode not in ('same', 'stagger'):
            raise ValueError('Режим расписания должен быть "same" или "stagger".')
        stagger_raw = data.get('stagger_minutes', 15)
        try:
            stagger_minutes = int(stagger_raw)
        except (TypeError, ValueError):
            raise ValueError('Сдвиг расписания должен быть целым числом минут (0–1440).')
        if not 0 <= stagger_minutes <= 1440:
            raise ValueError('Сдвиг расписания должен быть в диапазоне от 0 до 1440 минут.')
        copy_cover = bool(data.get('copy_cover', True))
        overrides = data.get('overrides') or {}
        if not isinstance(overrides, dict):
            raise ValueError('Поле overrides должно быть объектом.')

        with self.lock:
            source = self.store.job(source_id)
            if not source:
                raise APIError(404, 'Исходный черновик не найден.')
            if not source.get('video'):
                raise ValueError('Сначала прикрепите MP4 к исходному черновику.')
            source_target = source.get('target') or 'youtube_ru'
            targets = []
            seen = {source_target}
            for item in raw_targets:
                t = str(item or '').strip()
                if t not in TARGETS:
                    raise ValueError(f'Неизвестная площадка target={t}. Допустимо: {", ".join(TARGETS)}.')
                if t in seen:
                    continue
                seen.add(t)
                targets.append(t)
            if not targets:
                raise ValueError('Выберите хотя бы одну новую площадку, отличную от текущей.')

            base_tags = json.loads(source['tags']) if source.get('tags') else None
            base_schedule = instant(source['schedule']) if source.get('schedule') else None
            group_id = source.get('crosspost_group') or uuid.uuid4().hex
            prepared = []
            for idx, target in enumerate(targets, start=1):
                ov = overrides.get(target) or {}
                if not isinstance(ov, dict):
                    raise ValueError(f'overrides.{target} должен быть объектом.')
                if 'schedule' in ov:
                    sched_val = ov.get('schedule')
                elif base_schedule is not None:
                    delta = timedelta(minutes=0 if schedule_mode == 'same' else idx * stagger_minutes)
                    sched_val = iso(base_schedule + delta)
                else:
                    sched_val = None
                tags_val = ov['tags'] if 'tags' in ov else base_tags
                if isinstance(tags_val, str):
                    tags_val = [s.strip() for s in tags_val.split(',') if s.strip()] or None
                payload = {
                    'title': ov.get('title', source['title']),
                    'description': ov.get('description', source['description']),
                    'privacy': ov.get('privacy', source['privacy']),
                    'audience': bool(ov.get('audience', source['audience'])),
                    'notify': bool(ov.get('notify', source['notify'])),
                    'schedule': sched_val,
                    'tags': tags_val,
                    'target': target,
                }
                fields = parse_job(payload)
                pf_preview = preflight_job({**fields, 'id': 'preview', 'state': 'draft', 'video': source['video'],
                                            'cover': source.get('cover') if copy_cover else None})
                hard_errors = [e for e in pf_preview['errors'] if e.startswith('competitor_boilerplate:')]
                if hard_errors:
                    raise ValueError(f'[{target}] {hard_errors[0]}')
                prepared.append((target, fields))

            created_ids = []
            created_files = []
            try:
                for target, fields in prepared:
                    new_id = uuid.uuid4().hex
                    video_copy = self._clone_media_file(source['video'], new_id)
                    created_files.append(video_copy)
                    cover_copy = None
                    if copy_cover and source.get('cover'):
                        cover_copy = self._clone_media_file(source['cover'], new_id)
                        created_files.append(cover_copy)
                    self.store.execute(
                        'INSERT INTO jobs(id,title,description,privacy,audience,notify,schedule,tags,target,'
                        'video,cover,auto,crosspost_group,qc_report) VALUES(?,?,?,?,?,?,?,?,?,?,?,0,?,?)',
                        (new_id, fields['title'], fields['description'], fields['privacy'],
                         fields['audience'], fields['notify'], fields['schedule'], fields['tags'],
                         target, video_copy, cover_copy, group_id, source.get('qc_report')),
                    )
                    created_ids.append(new_id)
                if source.get('crosspost_group') != group_id:
                    with self.store.connect() as db:
                        self.store.update_job(db, source_id, {'crosspost_group': group_id})
            except Exception:
                for cid in created_ids:
                    self.store.execute('DELETE FROM jobs WHERE id=?', (cid,))
                for fname in created_files:
                    (self.store.media / fname).unlink(missing_ok=True)
                raise

        own_ids = {
            r['youtube_id']
            for r in self.store.rows('SELECT youtube_id FROM jobs WHERE youtube_id IS NOT NULL')
            if r.get('youtube_id')
        }
        source_redacted = self.redact(self.store.job(source_id))
        created = []
        pf_map = {source_target: preflight_job(self.store.job(source_id), media_dir=self.store.media, own_youtube_ids=own_ids)}
        warnings_list = []
        tiktok_job_id = source_id if source_target == 'tiktok' else None
        for cid in created_ids:
            row = self.store.job(cid)
            t = row['target']
            pf = preflight_job(row, media_dir=self.store.media, own_youtube_ids=own_ids)
            pf_map[t] = pf
            if t == 'tiktok':
                tiktok_job_id = cid
                tt_cap_err = [e for e in pf['errors'] if e.startswith('tiktok_caption_too_long:')]
                if tt_cap_err:
                    warnings_list.append(
                        f'TikTok: подпись превышает лимит 2200 символов ({tt_cap_err[0].split(": ", 1)[-1]}). '
                        'Черновик создан — обязательно сократите заголовок/подпись во вкладке «TikTok».'
                    )
            for w in pf['warnings']:
                warnings_list.append(f'[{t}] {w}')
            created.append(self.redact(row))

        self.log(f'{source_id} кросс-пост ({group_id}, mode={schedule_mode}, step={stagger_minutes}м) -> {", ".join(targets)}')
        return {
            'group_id': group_id,
            'schedule_mode': schedule_mode,
            'stagger_minutes': stagger_minutes,
            'copy_cover': copy_cover,
            'source': source_redacted,
            'created': created,
            'preflight': pf_map,
            'warnings': warnings_list,
            'platforms': platforms_status(self.store, self.google, self.tiktok),
            'tiktok_job_id': tiktok_job_id,
        }

    def _upload_external(self, id):
        job = self.store.job(id)
        target = job.get('target') or 'youtube_ru'
        video_path = self.store.media / job['video']
        cover_path = (self.store.media / job['cover']) if job.get('cover') else None
        try:
            res = dispatch_upload(target, self.store, self.tiktok, job, video_path, cover_path)
            fields = {
                'state': 'uploaded',
                'progress': 100,
                'channel': res.get('channel'),
                'remote_url': res.get('remote_url'),
                'remote_state': res.get('remote_state'),
                'remote_privacy': res.get('remote_privacy'),
                'message': None,
                'auto_next': None,
            }
            if res.get('id'):
                fields['youtube_id'] = res['id']
            with self.store.connect() as db:
                self.store.update_job(db, id, fields)
            self.log(f'{id} [{target}] загружено: {res.get("remote_url")}')
        except APIError as error:
            if error.status == 403:
                with self.store.connect() as db:
                    self.store.update_job(db, id, {'state': 'retryable', 'auto': 0, 'auto_next': None, 'message': str(error)})
                self.log(f'{id} [{target}] автопубликация остановлена (403): {error}')
            else:
                with self.store.connect() as db:
                    self.store.update_job(db, id, {'state': 'retryable', 'message': str(error)})
                self.log(f'{id} [{target}] ошибка: {error}')
        except Exception as error:
            with self.store.connect() as db:
                self.store.update_job(db, id, {'state': 'retryable', 'message': str(error)})
            self.log(f'{id} [{target}] ошибка: {error}')

    def stage_local_batch(self, items):
        if not isinstance(items, list) or not items:
            raise ValueError('Передайте непустой массив items.')
        pstat = platforms_status(self.store, self.google, self.tiktok)
        out = []
        for entry in items:
            target = str(entry.get('target', 'youtube_ru') or 'youtube_ru').strip()
            video_src = Path(entry.get('video_path', ''))
            if not video_src.is_file():
                raise ValueError(f'MP4 не найден: {video_src}')
            created = self.draft({**entry, 'target': target})
            jid = created['id']
            with video_src.open('rb') as vf:
                self.attach(jid, 'video', vf, video_src.stat().st_size)
            cover_raw = entry.get('cover_path')
            if cover_raw:
                cover_src = Path(cover_raw)
                if not cover_src.is_file():
                    raise ValueError(f'Обложка не найдена: {cover_src}')
                with cover_src.open('rb') as cf:
                    self.attach(jid, 'cover', cf, cover_src.stat().st_size)
            if entry.get('auto', True):
                self.arm(jid, {'auto': True})
            st = pstat.get(target, {})
            out.append({
                'id': jid,
                'target': target,
                'title': created['title'],
                'schedule': created.get('schedule'),
                'auto': bool(entry.get('auto', True)),
                'platform_ready': bool(st.get('ready')),
                'platform_detail': st.get('detail', ''),
            })
        return {'staged': out, 'platforms': pstat}

    def attach(self, id, kind, stream, size):
        maximum = MAX_VIDEO if kind == 'video' else MAX_COVER
        if not 16 <= size <= maximum:
            raise ValueError(f'Размер {kind} вне допустимого диапазона.')
        with self.lock:
            job = self.store.job(id)
            if not job or job['state'] != 'draft':
                raise ValueError('Файл можно заменить только в черновике.')
        first = stream.read(16)
        suffix = valid_asset(first, kind)
        name = f'{id}-{uuid.uuid4().hex}{suffix}'
        path = self.store.media / name
        try:
            with path.open('xb') as output:
                output.write(first)
                remaining = size - len(first)
                while remaining:
                    data = stream.read(min(remaining, 1024 * 1024))
                    if not data:
                        raise ValueError('Файл передан не полностью.')
                    output.write(data)
                    remaining -= len(data)
            with self.lock:
                current = self.store.job(id)
                if current['state'] != 'draft' or current['version'] != job['version']:
                    raise ValueError('Черновик изменился. Прикрепите файл снова.')
                with self.store.connect() as db:
                    update_fields = {kind: name, 'version': job['version'] + 1}
                    if kind == 'video':
                        update_fields['qc_report'] = None
                    self.store.update_job(db, id, update_fields)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        if job[kind]:
            old_path = self.store.media / job[kind]
            old_path.unlink(missing_ok=True)
            if kind == 'video':
                old_path.with_suffix('.qc_report.json').unlink(missing_ok=True)
                (self.store.media / f'{id}.qc_report.json').unlink(missing_ok=True)
        return self.redact(self.store.job(id))

    def config(self):
        cfg = self.google.config()
        return {'hasKey': bool(cfg.get('api_key')), 'hasOAuth': bool(cfg.get('client_id')),
                'target': self.store.get('target'), 'channel': self.store.get('channel'),
                'hasAccess': bool(self.store.get('token', {}, secret=True).get('access_token'))}

    def configure(self, data):
        target = data.get('target', '')
        if not CHANNEL_ID.fullmatch(target):
            raise ValueError('Укажите идентификатор канала YouTube вида UC…')
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise APIError(409, 'Дождитесь окончания передачи перед сменой канала.')
            previous = self.google.config()
            cfg = previous.copy()
            key = data.get('apiKey', '').strip()
            if key:
                if not (20 <= len(key) <= 120 and key.isascii() and all(c.isalnum() or c in '-_' for c in key)):
                    raise ValueError('Проверьте ключ Google API.')
                cfg['api_key'] = key
            credentials = data.get('oauth')
            if credentials:
                installed = credentials.get('installed', {})
                client = installed.get('client_id', '')
                secret = installed.get('client_secret', '')
                if not client.endswith('.apps.googleusercontent.com') or not secret:
                    raise ValueError('Загрузите JSON OAuth-клиента Google типа Desktop app.')
                cfg.update(client_id=client, client_secret=secret)
            if (self.store.get('target') != target or any(
                    previous.get(key) != cfg.get(key) for key in ('client_id', 'client_secret'))):
                self.store.set('channel', None)
                self.store.set('token', None, secret=True)
            self.store.set('target', target)
            if cfg != previous:
                self.store.set('google', cfg, secret=True)
        return self.config()

    def begin_upload(self, id, data):
        if data.get('approve') is not True:
            raise ValueError('Подтвердите параметры выпуска.')
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise APIError(409, 'Уже идёт передача. Дождитесь окончания и повторите.')
            job = self.store.job(id)
            if not job or job['state'] not in ('draft', 'retryable'):
                raise APIError(409, 'Этот ролик уже отправлен или требует сверки с YouTube.')
            if job['version'] != data.get('version') or not job['video']:
                raise ValueError('Обновите черновик и прикрепите MP4.')
            if job['schedule'] and instant(job['schedule']) <= now() + timedelta(minutes=1):
                raise ValueError('Укажите будущее время минимум через минуту.')
            target = job.get('target') or 'youtube_ru'
            if target == 'tiktok':
                raise ValueError('Для публикации в TikTok откройте вкладку «TikTok» и подтвердите параметры выпуска вручную.')
            if target in ('vk', 'youtube_en'):
                if target == 'vk':
                    cfg = self.store.get('vk-config', {}, secret=True) or {}
                    if not (cfg.get('token') or cfg.get('refresh_token')):
                        raise APIError(401, 'VK не подключён. Добавьте токен в разделе «Настройки».')
                else:
                    if not self.store.get('google-en-token', {}, secret=True).get('refresh_token'):
                        raise APIError(401, 'YouTube EN не подключён. Импортируйте токен в разделе «Настройки».')
                with self.store.connect() as db:
                    self.store.update_job(db, id, {'state': 'sending', 'progress': 0, 'message': None})
                self.worker = threading.Thread(target=self._upload_external, args=(id,), daemon=True)
                self.worker.start()
                return self.redact(self.store.job(id))
            channel = self.google.owned_channel()
            if data.get('channel') != channel['id'] or (job['channel'] and job['channel'] != channel['id']):
                raise APIError(409, 'Выберите тот канал, который вы подтвердили для этого ролика.')
            if not any(row['id'] == channel['id'] for row in self.google.channels()):
                raise APIError(403, 'Google больше не подтверждает доступ к выбранному каналу.')
            with self.store.connect() as db:
                self.store.update_job(db, id, {'state': 'sending', 'message': None, 'channel': channel['id']})
            self.worker = threading.Thread(target=self.upload, args=(id,), daemon=True)
            self.worker.start()
        return self.redact(self.store.job(id))

    def upload(self, id):
        job = self.store.job(id)
        session = job['session']
        path = self.store.media / job['video']
        try:
            size = path.stat().st_size
            if session:
                try:
                    offset, done = self.google.transfer(session, size)
                except APIError as error:
                    if error.status in (404, 410):
                        with self.store.connect() as db:
                            self.store.update_job(db, id, {'state': 'review', 'message':
                                'Сеанс Google закончился. Сверьте, появился ли ролик в YouTube Studio.'})
                        self.log(f'{id} требует сверки: сеанс Google закончился')
                        return
                    raise
            else:
                session = self.google.open_upload(job, size)
                with self.store.connect() as db:
                    self.store.update_job(db, id, {'session': session})
                offset, done = 0, None
            with path.open('rb') as media:
                while done is None and offset < size:
                    media.seek(offset)
                    next_offset, done = self.google.transfer(session, size, offset, media.read(CHUNK))
                    if not offset < next_offset <= size:
                        raise APIError(502, 'Google не подтвердил полученные байты. Можно повторить передачу.')
                    offset = next_offset
                    with self.store.connect() as db:
                        self.store.update_job(db, id, {'progress': min(99, offset * 100 // size)})
            if not done:
                raise APIError(502, 'Передача завершилась без идентификатора видео. Повторите сверку сеанса.')
            summary = video_summary(done)
            with self.store.connect() as db:
                self.store.update_job(db, id, {'state': 'uploaded', 'progress': 100, 'session': None,
                    'youtube_id': summary['id'], 'remote_state': summary['uploadState'],
                    'remote_privacy': summary['privacy'], 'message': None, 'auto_next': None})
            self.log(f'{id} загружено в YouTube: {summary["id"]}')
            if job['cover']:
                try:
                    self.google.thumbnail(summary['id'], self.store.media / job['cover'])
                except APIError as error:
                    with self.store.connect() as db:
                        self.store.update_job(db, id, {'message': f'Видео загружено. Обложка: {error}'})
            self.sync()
        except Exception as error:  # любая ошибка не должна оставлять ролик в состоянии sending
            with self.store.connect() as db:
                current = self.store.job(id)
                if current['youtube_id']:
                    self.store.update_job(db, id, {'message': current['message'] or 'Видео загружено. Обновите статус.'})
                else:
                    self.store.update_job(db, id, {'state': 'retryable', 'message': str(error)})
            self.log(f'{id} передача прервана: {error}')

    def sync(self, *, background=False):
        channel = self.google.owned_channel()
        jobs = self.store.rows('SELECT * FROM jobs WHERE youtube_id IS NOT NULL AND channel=?', (channel['id'],))
        if background:
            jobs = [job for job in jobs if not job['published'] or
                    now() - instant(job['published']) < timedelta(hours=24, minutes=10)]
        by_id = {}
        for job in jobs:
            by_id.setdefault(job['youtube_id'], []).append(job)
        ids = list(by_id)
        checked = iso(now())
        videos = []
        for start in range(0, len(ids), 50):
            for record in self.google.videos(ids[start:start + 50], owner=True):
                row = video_summary(record)
                if row['channel'] != channel['id']:
                    continue
                videos.append(row)
                with self.store.connect() as db:
                    for job in by_id[row['id']]:
                        published = row['published'] if row['privacy'] == 'public' else job['published']
                        self.store.update_job(db, job['id'], {'remote_privacy': row['privacy'],
                            'remote_state': row['uploadState'], 'published': published})
                    if row['privacy'] == 'public':
                        db.execute('INSERT OR IGNORE INTO snapshots VALUES (?,?,?,?,?)',
                                   (row['id'], checked, row['views'], row['likes'], row['comments']))
        return {'checked': checked, 'videos': videos}

    def watch(self):
        def loop():
            while not self.stop.is_set():
                try:
                    self.store.execute("UPDATE ideas SET title='',channel='' WHERE saved < datetime('now','-30 days') "
                                       "AND (title<>'' OR channel<>'')")
                    if self.store.get('channel'):
                        self.sync(background=True)
                except (APIError, ValueError, OSError):
                    pass
                self.stop.wait(270)
        threading.Thread(target=loop, daemon=True).start()

    def import_manifest(self, manifest, released=None):
        source = Path(manifest).resolve()
        rows = json.loads(source.read_text(encoding='utf-8-sig'))
        release = json.loads(Path(released).read_text(encoding='utf-8-sig')) if released else {}
        imported = 0
        for item in rows:
            key = hashlib.sha256(f"{source}|{item['slug']}".encode()).hexdigest()
            if self.store.one('SELECT id FROM jobs WHERE source=?', (key,)):
                continue
            id = self.draft({'title': item['title'], 'description': item['description']})['id']
            try:
                for field, kind in (('video', 'video'), ('thumbnail', 'cover')):
                    if not item.get(field):
                        continue
                    path = Path(item[field])
                    with path.open('rb') as file:
                        self.attach(id, kind, file, path.stat().st_size)
                settings = {'source': key}
                old = release.get(item['slug'])
                if old and VIDEO_ID.fullmatch(old.get('videoId', '')):
                    settings.update({'youtube_id': old['videoId'], 'state': 'archive', 'channel': self.store.get('target'),
                                     'published': old.get('publishedAt'), 'remote_privacy': old.get('privacy'),
                                     'remote_state': old.get('uploadStatus')})
                with self.store.connect() as db:
                    self.store.update_job(db, id, settings)
            except Exception:
                orphan = self.store.job(id)
                self.store.execute('DELETE FROM jobs WHERE id=?', (id,))
                for name in (orphan['video'], orphan['cover']):
                    if name:
                        (self.store.media / name).unlink(missing_ok=True)
                raise
            imported += 1
        return imported
