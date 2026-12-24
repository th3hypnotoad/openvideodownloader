# Open Video Downloader

An open-source native Linux desktop GUI for downloading videos and audio from YouTube, Instagram, TikTok, Vimeo, X, and 1,000+ other link-based sites.

Built with **Python**, **GTK 4 + Libadwaita**, **`yt-dlp`**, and **`ffmpeg`**.

## Features

- **Wide Site Support**: Powered by `yt-dlp` for YouTube, Instagram, TikTok, X, Vimeo, Twitch, and 1,000+ supported sites.
- **Link Preview**: Inspect any link before downloading to preview its title, creator, duration, site, and thumbnail.
- **Format & Quality Presets**: Download Best Video (MP4), Best Quality (Original), 1080p MP4, 720p MP4, or Audio Only (MP3 / M4A), with an optional **Custom File Name** field.
- **Browser Cookies**: Optionally read cookies from Firefox, Chrome, Chromium, Brave, Edge, or Vivaldi for login-gated or rate-limited links (such as Instagram).
- **Optional Multi-Link Queue Mode**: Off by default to keep single-link downloads fast; toggle **Multi-Link Queue Mode** on under Download Options to queue links one by one or via **Paste List…**, track per-item progress, skip or retry items, and clear finished jobs.
- **Playlist & Metadata Controls**: Choose single-video or full-playlist downloads and embed metadata automatically.
- **Responsive Native UI**: Non-blocking background downloads with live progress bar, speed, ETA, cancel support, one-click **Show in Folder** with the downloaded file selected, and an optional **Show in Folder After Download** toggle.

## Requirements

- Linux (Wayland or X11)
- Python 3.10+
- `yt-dlp`, `Pillow`, and `PyGObject` (`gi`)
- GTK 4 & Libadwaita (`libadwaita`)
- `ffmpeg` (for merging video/audio streams and MP3/M4A extraction)

### Installing System Dependencies

**Arch Linux / Manjaro**
```bash
sudo pacman -S python-gobject gtk4 libadwaita yt-dlp ffmpeg python-pillow
```

**Fedora**
```bash
sudo dnf install python3-gobject gtk4 libadwaita yt-dlp ffmpeg python3-pillow
```

**Ubuntu / Debian**
```bash
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 ffmpeg python3-pil
pip install yt-dlp
```

## Quick Start

```bash
git clone https://github.com/th3hypnotoad/openvideodownloader.git
cd openvideodownloader
python3 run.py
```

Or run as a Python module:

```bash
python3 -m open_video_downloader
```

## Desktop Launcher (Linux)

Install the app icon and `.desktop` launcher into your user application menu (works on KDE Plasma, GNOME, and standard freedesktop launchers):

```bash
./install_desktop.sh
```

To remove the launcher and icons later:

```bash
./uninstall_desktop.sh
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

## Credits

Created by [th3hypnotoad](https://github.com/th3hypnotoad).

Built with open-source components:
- [yt-dlp](https://github.com/yt-dlp/yt-dlp) (The Unlicense)
- [FFmpeg](https://ffmpeg.org/) (invoked externally)
- [GTK 4](https://www.gtk.org/), [Libadwaita](https://gnome.pages.gitlab.gnome.org/libadwaita/), and PyGObject (LGPL v2.1+)

## License

Released under the [MIT License](LICENSE) © 2026 [th3hypnotoad](https://github.com/th3hypnotoad).
