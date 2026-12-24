# Changelog

All notable changes to **Open Video Downloader** will be documented in this file.

## [Unreleased] - 0.2.0

### Added
- _In development._

## [0.1.0] - 2026-12-24

### Added
- Native Linux GTK 4 + Libadwaita GUI (`Open Video Downloader`).
- `yt-dlp` download engine with `ffmpeg` stream merging and audio extraction.
- Link inspection with title, creator, site, duration, and thumbnail preview.
- Format presets: Best Video (MP4), Best Quality (Original), 1080p MP4, 720p MP4, Audio Only (MP3), and Audio Only (M4A).
- Browser cookie integration (Firefox, Chrome, Chromium, Brave, Edge, Vivaldi) for login-gated or rate-limited links.
- Single-video / full-playlist toggle and metadata embedding toggle.
- Optional **Multi-Link Queue Mode** (off by default) with batch URL pasting, live per-item progress, skip/stop controls, retry failed, and clear finished.
- Clean play-button SVG & PNG app icons, `.desktop` launcher entry, and Linux install/uninstall scripts (`install_desktop.sh` / `uninstall_desktop.sh`).
- Unit test suite (`tests/test_downloader.py`) and GitHub Actions CI workflow.
