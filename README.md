# Kadr Video Studio

**Kadr Video Studio** is a free, open-source, local-first Windows desktop application for independent creators, educators, and small video teams to prepare, preview, validate, publish, and analyze short-form videos across **TikTok**, **YouTube**, and **VK Video** using official platform APIs.

- **Documentation & Interactive Compliance Demo:** https://empath19951710-svg.github.io/kadr-docs/
- **Privacy Policy:** https://empath19951710-svg.github.io/kadr-docs/privacy.html
- **Terms of Service:** https://empath19951710-svg.github.io/kadr-docs/terms.html
- **License:** MIT

## Features

- **TikTok Integration (Login Kit, Display API & Content Posting API v2)**
  - Browser OAuth 2.0 + PKCE (`S256`) on loopback `http://127.0.0.1:8765/oauth/tiktok`
  - Scopes: `user.info.basic`, `video.list`, `video.upload`, `video.publish`
  - Fetches live creator profile, avatar, allowed privacy options, interaction limits, and max duration via `/v2/post/publish/creator_info/query/`
  - Compliant Direct Post composer: inline MP4 preview, editable caption (up to 2,200 chars), **manual privacy dropdown with no pre-selected default**, interaction toggles (Comment / Duet / Stitch) **off by default**, commercial content disclosure (*Your Brand* / *Branded Content* blocking `SELF_ONLY`), and mandatory TikTok Music Usage Confirmation
  - Supports both **Direct Post** (`video.publish`) and **Inbox Drafts** (`video.upload`)
  - Tracks public video metrics (views, likes, comments, shares) with CSV export/import
- **YouTube Integration (Data API v3 & Analytics API)**
  - Resumable MP4 uploads with restart recovery, scheduled `publishAt`, cover thumbnails, metadata validation, and retention/channel analytics
- **VK Video / VK Clips (`video.save` with `wallpost=0`)**
  - Uploads strictly to connected community videos without posting to personal walls or stories
- **Local-First Security & Reliability**
  - Zero third-party cloud database — all drafts, media, and SQLite analytics stay on the user's PC
  - OAuth keys and tokens are encrypted at rest with **Windows DPAPI**
  - Local HTTP server binds strictly to `127.0.0.1` with CSP, `Host`, `Origin`, and `X-Kadr: local` checks
  - Built-in preflight linter (`preflight.py`) catches oversized captions, missing assets, bad characters, and boilerplate links before publishing

## Requirements

- Windows 10 or Windows 11 (required for native DPAPI token encryption)
- Python 3.11+ (standard library only — **zero pip dependencies required**)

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
3. Open `http://127.0.0.1:8765` in your browser.
4. *(Optional)* Register as a background Windows Scheduled Task for the current user:
   ```powershell
   .\Install-KadrService.ps1
   ```
   Remove it anytime with `.\Uninstall-KadrService.ps1`.

## Connecting Your Creator Accounts

### TikTok
1. Open [TikTok for Developers](https://developers.tiktok.com/) and create an app with **Login Kit**, **Display API**, and **Content Posting API**.
2. Register the redirect URI `http://127.0.0.1:8765/oauth/tiktok` (update the port if using `-Port`).
3. Enable scopes: `user.info.basic`, `video.list`, `video.upload`, `video.publish`.
4. Open **Settings → TikTok** in Kadr Video Studio, enter your **Client Key** and **Client Secret**, click **Save**, and click **Sign in with TikTok**.

### YouTube
1. Create a Desktop App OAuth client in [Google Cloud Console](https://console.cloud.google.com/apis/dashboard) with YouTube Data API v3 and YouTube Analytics API enabled.
2. Open **Settings → YouTube / Google**, upload your OAuth JSON, enter your channel ID (`UC...`), save, and sign in with Google.

### VK Video
Configure a community token (`video,groups` permissions) via `POST /api/platforms/vk` with `{"token": "...", "group_id": 123456}`.

## Running Tests

```powershell
python -m unittest discover -s . -p 'test_*.py'
```

Tests run against a temporary local directory and mock HTTP responses — no real accounts or uploads are used.

## Revoking Access & Deleting Data

Revoke permissions anytime in your TikTok, Google, or VK account security settings. To erase all local drafts, analytics, and encrypted tokens, stop Kadr Video Studio and delete the local `data/` directory.

## Contributing & Support

Issues and pull requests are welcome at [github.com/empath19951710-svg/kadr-studio](https://github.com/empath19951710-svg/kadr-studio/issues).
