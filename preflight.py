"""Deterministic pre-flight linter for Kadr drafts before publication.

Catches common quality and policy issues without mutating data or calling networks:
  - Foreign competitor link boilerplate ('Тема выпуска в свежем срезе')
  - Unexpected third-party YouTube URLs in descriptions
  - Platform length limits (YouTube title/desc/tags, TikTok caption)
  - Missing MP4/cover files on disk
  - Stale auto-publish schedules
"""
import json
import math
import re
from datetime import timedelta
from pathlib import Path

from google_api import instant, now

COMP_BOILERPLATE_RE = re.compile(r"Тема\s+выпуска\s+в\s+свежем\s+срезе", re.IGNORECASE)
YT_URL_RE = re.compile(r"https?://(?:www\.)?(?:youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})")
DUP_LINE_RE = re.compile(r"^(https?://\S+)$")
VALID_QC_STATUSES = ("PASS", "WARN", "FAIL")


def _num_or_none(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return round(float(value), 3)
    return None


def validate_qc_report(raw):
    """Parse and normalize a qc_report.json payload matching ECOSYSTEM.md / qc_check.py."""
    if isinstance(raw, str):
        data = json.loads(raw)
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError("qc_report должен быть JSON-объектом.")
    if not isinstance(data, dict):
        raise ValueError("qc_report должен быть JSON-объектом.")
    status = str(data.get("status") or "").strip().upper()
    if status not in VALID_QC_STATUSES:
        raise ValueError(f"status в qc_report должен быть одним из: {', '.join(VALID_QC_STATUSES)}.")
    failures = data.get("failures") if isinstance(data.get("failures"), list) else []
    warnings = data.get("warnings") if isinstance(data.get("warnings"), list) else []
    fix_hint = data.get("fix_hint")
    return {
        "status": status,
        "LUFS": _num_or_none(data.get("LUFS")),
        "true_peak": _num_or_none(data.get("true_peak")),
        "lra": _num_or_none(data.get("lra")),
        "av_delta_sec": _num_or_none(data.get("av_delta_sec")),
        "whisper_similarity": _num_or_none(data.get("whisper_similarity")),
        "decode_ok": data.get("decode_ok") if isinstance(data.get("decode_ok"), bool) else None,
        "failures": [str(x)[:300] for x in failures[:20]],
        "warnings": [str(x)[:300] for x in warnings[:20]],
        "frozen_count": len(data["frozen_segments"]) if isinstance(data.get("frozen_segments"), list) else int(data.get("frozen_count") or 0),
        "text_issue_count": len(data["text_issues"]) if isinstance(data.get("text_issues"), list) else int(data.get("text_issue_count") or 0),
        "safe_zone_issue_count": len(data["safe_zone_issues"]) if isinstance(data.get("safe_zone_issues"), list) else int(data.get("safe_zone_issue_count") or 0),
        "sheet_path": str(data["sheet_path"])[:300] if data.get("sheet_path") else None,
        "fix_hint": str(fix_hint).strip()[:600] if fix_hint else None,
    }


def load_qc_report(job, media_dir=None):
    """Return (normalized_qc_dict, source) or (None, None)."""
    raw = job.get("qc_report")
    if raw:
        try:
            return validate_qc_report(raw), "db"
        except (ValueError, TypeError, json.JSONDecodeError):
            pass
    candidates = []
    if media_dir is not None:
        mdir = Path(media_dir)
        if job.get("video"):
            candidates.append((mdir / str(job["video"])).with_suffix(".qc_report.json"))
        if job.get("id"):
            candidates.append(mdir / f"{job['id']}.qc_report.json")
    source_val = job.get("source")
    if isinstance(source_val, str) and source_val.strip():
        src_path = Path(source_val)
        if src_path.suffix.lower() == ".mp4":
            candidates.append(src_path.with_name("qc_report.json"))
            candidates.append(src_path.with_suffix(".qc_report.json"))
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size <= 256 * 1024:
                return validate_qc_report(path.read_text(encoding="utf-8")), "sidecar"
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
    return None, None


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
        tt_yt = YT_URL_RE.findall(desc)
        if tt_yt:
            warnings.append(
                f"tiktok_youtube_url: В описании TikTok есть некликабельная ссылка YouTube ({', '.join(sorted(set(tt_yt))[:3])})."
            )
    if target == "vk" and len(desc) > 4000:
        warnings.append(f"vk_desc_long: {len(desc)} символов — проверьте, что текст не обрезается в VK Видео.")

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

    # 6. Automated QC report (qc_report.json from qc_check.py / ECOSYSTEM.md)
    qc, qc_source = load_qc_report(job, media_dir=media_dir)
    qc_payload = None
    if qc:
        qc_payload = {**qc, "source": qc_source}
        if qc["status"] == "FAIL":
            detail = "; ".join(qc["failures"][:3]) or "ошибка авто-ОТК"
            hint = f" · Что исправить: {qc['fix_hint']}" if qc.get("fix_hint") else ""
            errors.append(f"qc_fail: Авто-ОТК FAIL — {detail}{hint}")
        elif qc["status"] == "WARN":
            detail = "; ".join(qc["warnings"][:3]) or "есть замечания авто-ОТК"
            hint = f" · Что исправить: {qc['fix_hint']}" if qc.get("fix_hint") else ""
            warnings.append(f"qc_warn: Авто-ОТК WARN — {detail}{hint}")

    return {
        "id": job.get("id"),
        "target": target,
        "title": title[:80],
        "state": job.get("state"),
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "qc": qc_payload,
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
        "qc_failed": sum(1 for x in items if (x.get("qc") or {}).get("status") == "FAIL"),
        "qc_warn": sum(1 for x in items if (x.get("qc") or {}).get("status") == "WARN"),
        "items": items,
    }
