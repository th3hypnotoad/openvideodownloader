# Contributing to Open Video Downloader

Thanks for your interest in contributing!

## Development Setup

1. Ensure system dependencies are installed (Python 3.10+, GTK 4, Libadwaita, PyGObject, `yt-dlp`, `ffmpeg`, `Pillow`).
2. Run the app locally from the repository root:

   ```bash
   python3 run.py
   ```

## Running Tests

Keep the `yt-dlp` backend (`open_video_downloader/downloader.py`) free of GTK imports so it remains cleanly testable in headless environments.

```bash
python3 -m unittest discover -s tests -v
```

Validate the desktop entry after any changes to `assets/io.github.openvideodownloader.App.desktop`:

```bash
desktop-file-validate assets/io.github.openvideodownloader.App.desktop
```

## Pull Requests

- Keep changes focused and well-tested.
- Avoid committing hardcoded personal paths (e.g., `/home/<user>`).
- Update `README.md` or `CHANGELOG.md` when adding user-facing features.
