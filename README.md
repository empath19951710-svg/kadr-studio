# Kadr Video Studio

**Kadr Video Studio** is a free, open-source, local-first Windows desktop application for independent creators, educators, and small video teams to prepare, preview, validate, cross-post, publish, and analyze short-form videos across **TikTok**, **YouTube**, and **VK Video** using official platform APIs.

> **v2.1.0 Highlights:** Cross-posting (`1 video → 4 platforms`), Content Calendar (`#calendar`), Unified Analytics & Shorts Retention (`#stats`), 5-step Onboarding Wizard, Bilingual `RU / EN` UI, Light / Dark themes, Auto Cover Frame Picker (`ffmpeg`), Preflight QC Reports (`qc_report.json`), and VK Server-side community postponed queue (`wallpost=0`, `from_group=1`).  
> **TikTok Status:** App **Kadr Video Studio** is **Approved & Live in Production** (`user.info.basic`, `video.list`, `video.upload`, `video.publish`).

- **Documentation & Interactive Compliance Demo:** https://empath19951710-svg.github.io/kadr-docs/
- **Privacy Policy:** https://empath19951710-svg.github.io/kadr-docs/privacy.html
- **Terms of Service:** https://empath19951710-svg.github.io/kadr-docs/terms.html
- **License:** MIT

## Features

- **Cross-Posting (`1 video → 4 platforms`)**
  - Upload an MP4 once and dispatch drafts to **YouTube RU**, **YouTube EN**, **VK Video**, and **TikTok**
  - Same-time or staggered scheduling (`15 / 30 / 60 / 120` min), cover sharing with per-platform override, and live preflight limit checks (`auto=0` enforced for TikTok)
- **Content Calendar (`#calendar`)**
  - Week and month grid views with platform badges, slot buckets, unscheduled drafts queue, and future conflict detection
- **Unified 4-Platform Analytics (`#stats`)**
  - Aggregated snapshots for 7 / 30 days, period deltas, Top-5 / Bottom-5 videos, and Shorts retention curves (`Stay%`, `@3s / @6s / @12s / @18s / @24s`)
- **TikTok Integration (Login Kit, Display API & Content Posting API v2)**
  - Browser OAuth 2.0 + PKCE (`S256`) on loopback `http://127.0.0.1:8765/oauth/tiktok`
  - Scopes: `user.info.basic`, `video.list`, `video.upload`, `video.publish`
  - Fetches live creator profile, avatar, allowed privacy options, interaction limits, and max duration via `/v2/post/publish/creator_info/query/`
  - Compliant Direct Post composer: inline MP4 preview, editable caption (up to 2,200 chars), **manual privacy dropdown with no pre-selected default**, interaction toggles (Comment / Duet / Stitch) **off by default**, commercial content disclosure (*Your Brand* / *Branded Content* blocking `SELF_ONLY`), and mandatory TikTok Music Usage Confirmation
  - Supports both **Direct Post** (`video.publish`) and **Inbox Drafts** (`video.upload`)
  - Tracks public video metrics (views, likes, comments, shares) with CSV export/import
- **YouTube Integration (Data API v3 & Analytics API)**
  - Dual-channel support (`youtube_ru` + `youtube_en`), resumable MP4 uploads with restart recovery, scheduled `publishAt`, cover thumbnails, metadata validation, and retention/channel analytics
- **VK Video / VK Clips (`video.save` with `wallpost=0`)**
  - Uploads strictly to connected community videos and schedules postponed community posts (`owner_id=-<gid>`, `from_group=1`, `publish_date`) without touching personal walls or stories
- **Auto Cover Frame Picker & Preflight QC**
  - Extracts 6 candidate frames (`10%..88%`) from any attached MP4 via local `ffmpeg`/`ffprobe` (`cover_frames.py`)
  - Built-in preflight linter (`preflight.py`) validates captions, assets, URLs, and optional `qc_report.json` (`PASS / WARN / FAIL` + `fix_hint`)
- **Onboarding Wizard, `RU / EN` UI & Themes**
  - 5-step guided setup wizard, live `RU / EN` interface toggle (`web/i18n.js`), customizable profile name, and `Dark` / `Light` themes stored locally
- **Local-First Security & Reliability**
  - Zero third-party cloud database — all drafts, media, and SQLite analytics stay on the user's PC
  - OAuth keys and tokens are encrypted at rest with **Windows DPAPI**
  - Local HTTP server binds strictly to `127.0.0.1` with strict CSP, `Host`, `Origin`, and `X-Kadr: local` checks

## Requirements

- Windows 10 or Windows 11 (required for native DPAPI token encryption)
- Python 3.11+ (standard library only — **zero pip dependencies required**)
- *(Optional)* `ffmpeg` / `ffprobe` on `PATH` (or `FFMPEG_BIN`) for Auto Cover Frame Picker

## Quick Start

1. Download the latest ZIP from [Releases](https://github.com/empath19951710-svg/kadr-studio/releases) or clone this repository:
   ```powershell
   git clone https://github.com/empath19951710-svg/kadr-studio.git
   cd kadr-studio
   ```
2. Start the local studio:
   ```powershell
   .\Start-Kadr.ps1
   ```
3. Open `http://127.0.0.1:8765` in your browser and follow the **Setup Wizard**.
4. *(Optional)* Register as a background Windows Scheduled Task for the current user:
   ```powershell
   .\Install-KadrService.ps1
   ```
   Remove it anytime with `.\Uninstall-KadrService.ps1`.

## Running Tests

```powershell
python -m unittest discover -s . -p 'test_*.py'
```

Tests run against a temporary local directory and mock HTTP responses — no real accounts or uploads are used.

## Revoking Access & Deleting Data

Revoke permissions anytime in your TikTok, Google, or VK account security settings. To erase all local drafts, analytics, and encrypted tokens, stop Kadr Video Studio and delete the local `data/` directory.

## Contributing & Support

Issues and pull requests are welcome at [github.com/empath19951710-svg/kadr-studio](https://github.com/empath19951710-svg/kadr-studio/issues).
