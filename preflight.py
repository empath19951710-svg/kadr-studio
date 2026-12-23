"""Deterministic pre-flight linter for Kadr drafts before publication.

Catches common quality and policy issues without mutating data or calling networks:
  - Foreign competitor link boilerplate ('Тема выпуска в свежем срезе')
  - Unexpected third-party YouTube URLs in descriptions
  - Platform length limits (YouTube title/desc/tags, TikTok caption)
  - Missing MP4/cover files on disk
  - Stale auto-publish schedules
"""
import json
import re
from datetime import timedelta
from pathlib import Path

from google_api import instant, now

COMP_BOILERPLATE_RE = re.compile(r"Тема\s+выпуска\s+в\s+свежем\s+срезе", re.IGNORECASE)
YT_URL_RE = re.compile(r"https?://(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})")
DUP_LINE_RE = re.compile(r"^(https?://\S+)$")


def _extract_tags(raw):
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    try:
        parsed = json.loads(raw)
        return [str(t).strip() for t in parsed if str(t).strip()] if isinstance(parsed, list) else []
    except (ValueError, TypeError):
        return []


def preflight_job(job, media_dir=None, own_youtube_ids=None):
    """Return {'id', 'target', 'title', 'ok', 'errors': [...], 'warnings': [...]}."""
    errors = []
    warnings = []
    target = (job.get("target") or "youtube_ru").strip()
    title = (job.get("title") or "").strip()
    desc = (job.get("description") or "").strip()
    tags = _extract_tags(job.get("tags"))
    own_ids = set(own_youtube_ids or ())

    # 1. Title checks
    if not title:
        errors.append("empty_title: Заголовок пуст.")
    elif target in ("youtube_ru", "youtube_en"):
        if len(title) > 100:
            errors.append(f"title_too_long: {len(title)}/100 символов.")
        elif len(title) > 70:
            warnings.append(f"title_truncation: {len(title)} символов (>70 обрезается на мобильных).")
    if "<" in title or ">" in title:
        errors.append("title_bad_chars: Заголовок содержит < или >.")

    # 2. Description / caption checks
    if "<" in desc or ">" in desc:
        errors.append("desc_bad_chars: Описание содержит < или >.")
    if target in ("youtube_ru", "youtube_en") and len(desc.encode("utf-8")) > 5000:
        errors.append(f"desc_too_long: {len(desc.encode('utf-8'))}/5000 байт.")
    if target == "tiktok":
        caption = f"{title}\n\n{desc}".strip() if desc else title
        if len(caption) > 2200:
            errors.append(f"tiktok_caption_too_long: {len(caption)}/2200 символов.")

    # Foreign competitor link boilerplate (hard block!)
    if COMP_BOILERPLATE_RE.search(desc) or COMP_BOILERPLATE_RE.search(title):
        errors.append("competitor_boilerplate: Найдена чужая ссылка «Тема выпуска в свежем срезе».")

    # Flag foreign YouTube links when own_youtube_ids set is supplied
    if own_ids:
        foreign = [vid for vid in YT_URL_RE.findall(desc) if vid not in own_ids]
        if foreign:
            warnings.append(f"external_youtube_link: Проверьте ссылки на YouTube ({', '.join(sorted(set(foreign))[:3])}).")

    # Duplicate URL lines
    seen_urls = set()
    for line in desc.splitlines():
        m = DUP_LINE_RE.match(line.strip())
        if m:
            u = m.group(1)
            if u in seen_urls:
                warnings.append(f"duplicate_url: Повтор ссылки {u[:60]}")
            seen_urls.add(u)

    # 3. Tags checks (YouTube)
    if target in ("youtube_ru", "youtube_en"):
        if len(tags) > 15:
            errors.append(f"too_many_tags: {len(tags)}/15 тегов.")
        if sum(len(t) for t in tags) > 450:
            errors.append("tags_too_long: Суммарная длина тегов >450 символов.")

    # 4. Media presence checks
    video_name = job.get("video")
    cover_name = job.get("cover")
    if media_dir is not None:
        mdir = Path(media_dir)
        if not video_name:
            if job.get("state") in ("draft", "retryable"):
                warnings.append("missing_video: Не прикреплён MP4.")
        else:
            vpath = mdir / str(video_name)
            if not vpath.is_file() or vpath.stat().st_size == 0:
                errors.append("video_file_missing: MP4 отсутствует или пуст на диске.")
        if target in ("youtube_ru", "youtube_en"):
            if not cover_name:
                warnings.append("missing_cover: Нет кастомной обложки.")
            else:
                cpath = mdir / str(cover_name)
                if not cpath.is_file() or cpath.stat().st_size == 0:
                    errors.append("cover_file_missing: Файл обложки отсутствует на диске.")

    # 5. Schedule sanity check for armed drafts
    if job.get("auto") and job.get("schedule"):
        try:
            sched = instant(job["schedule"])
            lead = timedelta(minutes=10) if target in ("youtube_ru", "youtube_en") else timedelta(minutes=0)
            if sched <= now() + lead and job.get("state") in ("draft", "retryable"):
                warnings.append(f"schedule_soon_or_past: Время выпуска {job['schedule']} уже рядом или прошло.")
        except (ValueError, TypeError):
            errors.append("invalid_schedule: Некорректный формат даты расписания.")

    return {
        "id": job.get("id"),
        "target": target,
        "title": title[:80],
        "state": job.get("state"),
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
    }


def preflight_store(store, states=("draft", "retryable")):
    """Run preflight on active jobs in Store."""
    placeholders = ",".join("?" for _ in states)
    jobs = store.rows(
        f"SELECT * FROM jobs WHERE state IN ({placeholders}) ORDER BY COALESCE(schedule,'9999'), updated",
        tuple(states),
    )
    own_ids = {
        r["youtube_id"]
        for r in store.rows("SELECT youtube_id FROM jobs WHERE youtube_id IS NOT NULL")
        if r.get("youtube_id")
    }
    items = [preflight_job(j, media_dir=store.media, own_youtube_ids=own_ids) for j in jobs]
    return {
        "checked": len(items),
        "failed": sum(1 for x in items if not x["ok"]),
        "warnings": sum(len(x["warnings"]) for x in items),
        "items": items,
    }
