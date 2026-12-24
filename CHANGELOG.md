# Changelog

All notable changes to **Open Video Downloader** will be documented in this file.

## [0.2.0] - 2026-12-24

### Added
- Optional **Custom File Name** input under Download Options (automatically sanitizes invalid characters, avoids duplicate extensions, and numbers playlist items).
- **Show in Folder After Download** toggle (off by default) to automatically open your file manager with the downloaded file highlighted/selected.
- One-click **Show in Folder** button on download completion toasts, plus file-selection reveal on Recent Downloads and completed queue items (via `Gtk.FileLauncher.open_containing_folder` with `org.freedesktop.FileManager1.ShowItems` / Dolphin fallback).
- Secret About dialog Easter egg: clicking the app icon 5 times launches an animated firework show.

### Changed
- Reordered Download Options to **Custom File Name**, **Format & Quality**, and **Save Folder**, moving secondary toggles (cookies, playlist, metadata, auto-reveal, and queue mode) into a collapsible **More Options** dropdown.
- Streamlined the About / Info dialog: removed the Details and Credits sections and linked `th3hypnotoad` directly to GitHub (`https://github.com/th3hypnotoad`).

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
