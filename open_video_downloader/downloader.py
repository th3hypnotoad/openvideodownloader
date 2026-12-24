"""Core yt-dlp download and metadata inspection engine for Open Video Downloader."""

from __future__ import annotations

import io
import re
import shutil
import threading
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yt_dlp
from PIL import Image

from open_video_downloader import __version__


class DownloadCancelledError(Exception):
    """Raised when a user cancels an active download."""


@dataclass(frozen=True)
class FormatPreset:
    """Download format preset mapping to yt-dlp format and postprocessor options."""

    id: str
    label: str
    ydl_format: str
    merge_output_format: str | None = None
    audio_only: bool = False
    audio_codec: str | None = None
    audio_quality: str = "192"


FORMAT_PRESETS: tuple[FormatPreset, ...] = (
    FormatPreset(
        id="best_mp4",
        label="Best Video (MP4)",
        ydl_format="bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
        merge_output_format="mp4",
    ),
    FormatPreset(
        id="best_original",
        label="Best Quality (Original)",
        ydl_format="bv*+ba/b",
    ),
    FormatPreset(
        id="mp4_1080",
        label="1080p Video (MP4)",
        ydl_format="bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b",
        merge_output_format="mp4",
    ),
    FormatPreset(
        id="mp4_720",
        label="720p Video (MP4)",
        ydl_format="bv*[height<=720][ext=mp4]+ba[ext=m4a]/bv*[height<=720]+ba/b[height<=720]/b",
        merge_output_format="mp4",
    ),
    FormatPreset(
        id="audio_mp3",
        label="Audio Only (MP3)",
        ydl_format="ba/b",
        audio_only=True,
        audio_codec="mp3",
        audio_quality="192",
    ),
    FormatPreset(
        id="audio_m4a",
        label="Audio Only (M4A)",
        ydl_format="ba[ext=m4a]/ba/b",
        audio_only=True,
        audio_codec="m4a",
        audio_quality="192",
    ),
)

PRESET_BY_ID: dict[str, FormatPreset] = {preset.id: preset for preset in FORMAT_PRESETS}

COOKIE_BROWSERS: tuple[tuple[str | None, str], ...] = (
    (None, "None (Public Links)"),
    ("firefox", "Firefox"),
    ("chrome", "Google Chrome"),
    ("chromium", "Chromium"),
    ("brave", "Brave"),
    ("edge", "Microsoft Edge"),
    ("vivaldi", "Vivaldi"),
)


@dataclass(frozen=True)
class DownloadOptions:
    """User-selected options for a download job."""

    url: str
    output_dir: Path
    preset_id: str = "best_mp4"
    cookies_from_browser: str | None = None
    allow_playlist: bool = False
    embed_metadata: bool = True
    custom_filename: str | None = None


@dataclass(frozen=True)
class MediaInfo:
    """Extracted metadata for a video or playlist link."""

    url: str
    title: str
    uploader: str
    duration: int | float | None
    extractor: str
    thumbnail_url: str | None = None
    is_playlist: bool = False
    entry_count: int | None = None


@dataclass(frozen=True)
class DownloadProgress:
    """Live progress snapshot emitted during a download."""

    status: str
    percent: float
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    speed: float | None = None
    eta: int | float | None = None
    filename: str | None = None
    message: str = ""


@dataclass(frozen=True)
class DownloadResult:
    """Final outcome of a download attempt."""

    success: bool
    title: str = ""
    filepath: Path | None = None
    error: str | None = None
    cancelled: bool = False


def has_ffmpeg() -> bool:
    """Return True if ffmpeg is available on PATH."""
    return shutil.which("ffmpeg") is not None


def default_download_dir() -> Path:
    """Return the user's Downloads folder if present, else home directory."""
    downloads = Path.home() / "Downloads"
    return downloads if downloads.exists() else Path.home()


def normalize_url(url: str) -> str:
    """Strip and validate an HTTP(S) media URL."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Please enter a video URL.")

    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Please enter a valid http:// or https:// link.")
    return cleaned


def format_duration(seconds: int | float | None) -> str:
    """Format a duration in seconds as MM:SS or H:MM:SS."""
    if seconds is None or seconds < 0:
        return "Unknown length"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_bytes(num_bytes: int | float | None) -> str:
    """Format a byte count into a human-readable string."""
    if num_bytes is None or num_bytes < 0:
        return ""
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TB"


def format_speed(speed: float | None) -> str:
    """Format transfer speed in bytes/sec."""
    if speed is None or speed <= 0:
        return ""
    return f"{format_bytes(speed)}/s"


def format_eta(eta: int | float | None) -> str:
    """Format estimated remaining time."""
    if eta is None or eta < 0:
        return ""
    return f"ETA {format_duration(eta)}"


_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_COMMON_MEDIA_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".mp3", ".m4a", ".wav", ".opus", ".ogg", ".flac"}


def sanitize_filename_stem(raw_name: str | None) -> str:
    """Clean a user-provided filename into a safe stem without extension or path chars."""
    if not raw_name:
        return ""
    cleaned = raw_name.strip()
    if not cleaned:
        return ""

    # Strip a common media extension if the user typed one so yt-dlp doesn't double it.
    lower = cleaned.lower()
    for ext in _COMMON_MEDIA_EXTS:
        if lower.endswith(ext) and len(cleaned) > len(ext):
            cleaned = cleaned[: -len(ext)].strip()
            break

    cleaned = _INVALID_FILENAME_CHARS_RE.sub("_", cleaned)
    cleaned = cleaned.strip(" .")
    return cleaned


def build_ydl_options(
    options: DownloadOptions,
    *,
    progress_hook: Callable[[dict], None] | None = None,
    postprocessor_hook: Callable[[dict], None] | None = None,
) -> dict:
    """Build a yt-dlp configuration dictionary for the given DownloadOptions."""
    preset = PRESET_BY_ID.get(options.preset_id)
    if preset is None:
        raise ValueError(f"Unknown format preset: {options.preset_id}")

    output_dir = Path(options.output_dir).expanduser()
    custom_stem = sanitize_filename_stem(options.custom_filename)
    if custom_stem:
        escaped_stem = custom_stem.replace("%", "%%")
        if options.allow_playlist:
            filename_tmpl = f"{escaped_stem} - %(playlist_index)s.%(ext)s"
        else:
            filename_tmpl = f"{escaped_stem}.%(ext)s"
    else:
        filename_tmpl = "%(title).180B [%(id)s].%(ext)s"

    ydl_opts: dict = {
        "format": preset.ydl_format,
        "outtmpl": str(output_dir / filename_tmpl),
        "noplaylist": not options.allow_playlist,
        "quiet": True,
        "no_warnings": True,
        "nocolor": True,
        "windowsfilenames": True,
        "retries": 3,
        "fragment_retries": 3,
    }

    if preset.merge_output_format:
        ydl_opts["merge_output_format"] = preset.merge_output_format

    postprocessors: list[dict] = []
    if preset.audio_only and preset.audio_codec:
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": preset.audio_codec,
                "preferredquality": preset.audio_quality,
            }
        )
    if options.embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata"})

    if postprocessors:
        ydl_opts["postprocessors"] = postprocessors

    if options.cookies_from_browser:
        ydl_opts["cookiesfrombrowser"] = (options.cookies_from_browser,)

    if progress_hook is not None:
        ydl_opts["progress_hooks"] = [progress_hook]

    if postprocessor_hook is not None:
        ydl_opts["postprocessor_hooks"] = [postprocessor_hook]

    return ydl_opts


def parse_progress_dict(data: dict) -> DownloadProgress:
    """Convert a yt-dlp progress hook dict into a DownloadProgress snapshot."""
    status = str(data.get("status", "downloading"))
    filename = data.get("filename")
    downloaded = data.get("downloaded_bytes")
    total = data.get("total_bytes") or data.get("total_bytes_estimate")
    speed = data.get("speed")
    eta = data.get("eta")

    if status == "finished":
        return DownloadProgress(
            status="processing",
            percent=1.0,
            downloaded_bytes=downloaded,
            total_bytes=total,
            filename=filename,
            message="Download finished — finalizing file…",
        )

    percent = 0.0
    if downloaded is not None and total and total > 0:
        percent = max(0.0, min(1.0, float(downloaded) / float(total)))
    else:
        frag_index = data.get("fragment_index")
        frag_count = data.get("fragment_count")
        if frag_index and frag_count and frag_count > 0:
            percent = max(0.0, min(1.0, float(frag_index) / float(frag_count)))

    parts: list[str] = [f"{percent * 100:.1f}%"]
    if downloaded is not None and total:
        parts.append(f"{format_bytes(downloaded)} / {format_bytes(total)}")
    elif downloaded is not None:
        parts.append(format_bytes(downloaded))
    speed_str = format_speed(speed)
    if speed_str:
        parts.append(speed_str)
    eta_str = format_eta(eta)
    if eta_str:
        parts.append(eta_str)

    return DownloadProgress(
        status="downloading",
        percent=percent,
        downloaded_bytes=downloaded,
        total_bytes=total,
        speed=speed,
        eta=eta,
        filename=filename,
        message=" • ".join(parts),
    )


def inspect_url(
    url: str,
    *,
    cookies_from_browser: str | None = None,
    allow_playlist: bool = False,
) -> MediaInfo:
    """Fetch metadata for a link without downloading media."""
    cleaned = normalize_url(url)
    ydl_opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "nocolor": True,
        "skip_download": True,
        "noplaylist": not allow_playlist,
        "extract_flat": "in_playlist",
    }
    if cookies_from_browser:
        ydl_opts["cookiesfrombrowser"] = (cookies_from_browser,)

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(cleaned, download=False)

    if not info:
        raise RuntimeError("Could not extract metadata for that link.")

    is_playlist = info.get("_type") == "playlist"
    entries = info.get("entries") if is_playlist else None
    entry_count = len(entries) if isinstance(entries, list) else None

    thumbnail_url = info.get("thumbnail")
    if not thumbnail_url and isinstance(entries, list) and entries:
        first = entries[0] or {}
        thumbnail_url = first.get("thumbnail")

    return MediaInfo(
        url=cleaned,
        title=str(info.get("title") or "Untitled media"),
        uploader=str(info.get("uploader") or info.get("channel") or "Unknown creator"),
        duration=info.get("duration"),
        extractor=str(info.get("extractor_key") or info.get("extractor") or "Web"),
        thumbnail_url=thumbnail_url,
        is_playlist=is_playlist,
        entry_count=entry_count,
    )


def fetch_thumbnail_png_bytes(url: str, max_size: tuple[int, int] = (320, 180)) -> bytes | None:
    """Download a remote thumbnail image and normalize it to PNG bytes for GTK."""
    if not url:
        return None
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"Mozilla/5.0 (X11; Linux x86_64) OpenVideoDownloader/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read()
    with Image.open(io.BytesIO(raw)) as img:
        img = img.convert("RGB")
        img.thumbnail(max_size, Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()


def _resolve_final_filepath(
    info: dict | None,
    ydl: object,
    postprocessed: Path | None,
    last_progress_file: Path | None,
) -> Path | None:
    """Resolve the authoritative final merged/converted output filepath from yt-dlp."""
    candidates: list[Path] = []

    if isinstance(info, dict):
        requested = info.get("requested_downloads")
        if isinstance(requested, list):
            for entry in requested:
                fp = (entry or {}).get("filepath")
                if fp:
                    candidates.append(Path(fp))

        # Playlist entries fallback
        entries = info.get("entries")
        if isinstance(entries, list):
            for item in reversed(entries):
                if not isinstance(item, dict):
                    continue
                req = item.get("requested_downloads")
                if isinstance(req, list) and req:
                    fp = (req[0] or {}).get("filepath")
                    if fp:
                        candidates.append(Path(fp))
                        break

    if postprocessed is not None:
        candidates.append(postprocessed)
    if last_progress_file is not None:
        candidates.append(last_progress_file)

    if isinstance(info, dict) and hasattr(ydl, "prepare_filename"):
        try:
            prepared = ydl.prepare_filename(info)
            if prepared:
                candidates.append(Path(prepared))
        except Exception:
            pass

    for path in candidates:
        if path.exists():
            return path
    return candidates[0] if candidates else None


def download_media(
    options: DownloadOptions,
    *,
    on_progress: Callable[[DownloadProgress], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> DownloadResult:
    """Download video/audio using yt-dlp with progress reporting and cancellation."""
    cleaned_url = normalize_url(options.url)
    output_dir = Path(options.output_dir).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)

    normalized_options = DownloadOptions(
        url=cleaned_url,
        output_dir=output_dir,
        preset_id=options.preset_id,
        cookies_from_browser=options.cookies_from_browser,
        allow_playlist=options.allow_playlist,
        embed_metadata=options.embed_metadata,
        custom_filename=options.custom_filename,
    )

    last_filepath: list[Path] = []
    postprocessed_filepath: list[Path] = []

    def _check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")

    def _progress_hook(data: dict) -> None:
        _check_cancel()
        filename = data.get("filename")
        if filename:
            last_filepath[:] = [Path(filename)]
        if on_progress is not None:
            on_progress(parse_progress_dict(data))

    def _postprocessor_hook(data: dict) -> None:
        _check_cancel()
        info_dict = data.get("info_dict") or {}
        filepath = info_dict.get("filepath") or info_dict.get("_filename")
        if filepath:
            postprocessed_filepath[:] = [Path(filepath)]
        if on_progress is not None and data.get("status") == "started":
            pp_name = data.get("postprocessor") or "Post-processing"
            on_progress(
                DownloadProgress(
                    status="processing",
                    percent=1.0,
                    message=f"Processing ({pp_name})…",
                )
            )

    ydl_opts = build_ydl_options(
        normalized_options,
        progress_hook=_progress_hook,
        postprocessor_hook=_postprocessor_hook,
    )

    try:
        _check_cancel()
        if on_progress is not None:
            on_progress(
                DownloadProgress(
                    status="starting",
                    percent=0.0,
                    message="Connecting and fetching stream info…",
                )
            )
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(cleaned_url, download=True)
            title = str((info or {}).get("title") or "Download complete")
            resolved_path = _resolve_final_filepath(
                info,
                ydl,
                postprocessed_filepath[0] if postprocessed_filepath else None,
                last_filepath[0] if last_filepath else None,
            )
            return DownloadResult(
                success=True,
                title=title,
                filepath=resolved_path,
            )
    except DownloadCancelledError:
        return DownloadResult(
            success=False,
            cancelled=True,
            error="Download cancelled.",
        )
    except Exception as exc:
        return DownloadResult(
            success=False,
            error=str(exc),
        )


_URL_SPLIT_RE = re.compile(r"[\s,]+")


def parse_url_list(raw_text: str) -> tuple[list[str], list[str]]:
    """Parse one or more HTTP(S) URLs from pasted/multi-line text.

    Returns (valid_urls, invalid_tokens), preserving order and deduplicating valid URLs.
    """
    valid: list[str] = []
    invalid: list[str] = []
    seen: set[str] = set()

    for token in _URL_SPLIT_RE.split(raw_text.strip()):
        cleaned = token.strip()
        if not cleaned:
            continue
        try:
            url = normalize_url(cleaned)
        except ValueError:
            invalid.append(cleaned)
            continue
        if url not in seen:
            seen.add(url)
            valid.append(url)

    return valid, invalid


@dataclass
class QueueItem:
    """Single download job managed inside a multi-link DownloadQueueManager."""

    options: DownloadOptions
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    title: str = ""
    status: str = "pending"  # pending | downloading | processing | completed | failed | cancelled
    progress: float = 0.0
    status_text: str = "Queued"
    filepath: Path | None = None
    error: str | None = None

    @property
    def display_title(self) -> str:
        return self.title or self.options.url

    @property
    def preset_label(self) -> str:
        preset = PRESET_BY_ID.get(self.options.preset_id)
        return preset.label if preset else self.options.preset_id


class DownloadQueueManager:
    """Sequential, thread-safe multi-link download queue."""

    def __init__(
        self,
        download_fn: Callable[..., DownloadResult] = download_media,
    ) -> None:
        self._download_fn = download_fn
        self._lock = threading.Lock()
        self._items: list[QueueItem] = []
        self._running = False
        self._stop_requested = False
        self._current_item_id: str | None = None
        self._current_cancel_event: threading.Event | None = None
        self._worker: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def items(self) -> list[QueueItem]:
        with self._lock:
            return list(self._items)

    def pending_count(self) -> int:
        with self._lock:
            return sum(1 for item in self._items if item.status == "pending")

    def enqueue(
        self,
        options_list: list[DownloadOptions],
        titles: dict[str, str] | None = None,
    ) -> list[QueueItem]:
        """Append one or more validated DownloadOptions to the queue."""
        added: list[QueueItem] = []
        title_map = titles or {}
        with self._lock:
            for opts in options_list:
                cleaned = normalize_url(opts.url)
                normalized = DownloadOptions(
                    url=cleaned,
                    output_dir=Path(opts.output_dir).expanduser(),
                    preset_id=opts.preset_id,
                    cookies_from_browser=opts.cookies_from_browser,
                    allow_playlist=opts.allow_playlist,
                    embed_metadata=opts.embed_metadata,
                    custom_filename=opts.custom_filename,
                )
                item = QueueItem(
                    options=normalized,
                    title=title_map.get(cleaned, ""),
                )
                self._items.append(item)
                added.append(item)
        return added

    def remove_item(self, item_id: str) -> bool:
        """Remove an item if it is not currently downloading."""
        with self._lock:
            if item_id == self._current_item_id and self._running:
                return False
            before = len(self._items)
            self._items = [it for it in self._items if it.id != item_id]
            return len(self._items) < before

    def clear_finished(self) -> int:
        """Remove completed, failed, and cancelled items."""
        with self._lock:
            finished = {"completed", "failed", "cancelled"}
            kept = [it for it in self._items if it.status not in finished]
            removed = len(self._items) - len(kept)
            self._items = kept
            return removed

    def retry_item(self, item_id: str) -> bool:
        """Reset a single failed or cancelled item back to pending."""
        with self._lock:
            for item in self._items:
                if item.id == item_id and item.status in {"failed", "cancelled"}:
                    item.status = "pending"
                    item.progress = 0.0
                    item.status_text = "Queued"
                    item.error = None
                    return True
            return False

    def retry_failed(self) -> int:
        """Reset all failed or cancelled items back to pending."""
        count = 0
        with self._lock:
            for item in self._items:
                if item.status in {"failed", "cancelled"}:
                    item.status = "pending"
                    item.progress = 0.0
                    item.status_text = "Queued"
                    item.error = None
                    count += 1
        return count

    def cancel_current(self) -> None:
        """Cancel only the currently active item; remaining items continue."""
        with self._lock:
            if self._current_cancel_event is not None:
                self._current_cancel_event.set()

    def stop_all(self) -> None:
        """Cancel the currently active item and stop processing the rest of the queue."""
        with self._lock:
            self._stop_requested = True
            if self._current_cancel_event is not None:
                self._current_cancel_event.set()

    def start(
        self,
        *,
        on_item_update: Callable[[QueueItem], None] | None = None,
        on_queue_state: Callable[[bool], None] | None = None,
    ) -> bool:
        """Start processing pending items in a background thread."""
        with self._lock:
            if self._running:
                return False
            if not any(item.status == "pending" for item in self._items):
                return False
            self._running = True
            self._stop_requested = False

        if on_queue_state is not None:
            on_queue_state(True)

        def _worker() -> None:
            try:
                while True:
                    with self._lock:
                        if self._stop_requested:
                            break
                        next_item = next(
                            (it for it in self._items if it.status == "pending"),
                            None,
                        )
                        if next_item is None:
                            break
                        cancel_event = threading.Event()
                        self._current_item_id = next_item.id
                        self._current_cancel_event = cancel_event
                        next_item.status = "downloading"
                        next_item.progress = 0.0
                        next_item.status_text = "Starting…"
                        next_item.error = None

                    if on_item_update is not None:
                        on_item_update(next_item)

                    def _on_progress(progress: DownloadProgress, item: QueueItem = next_item) -> None:
                        with self._lock:
                            item.status = (
                                "processing" if progress.status == "processing" else "downloading"
                            )
                            item.progress = progress.percent
                            if progress.message:
                                item.status_text = progress.message
                        if on_item_update is not None:
                            on_item_update(item)

                    result = self._download_fn(
                        next_item.options,
                        on_progress=_on_progress,
                        cancel_event=cancel_event,
                    )

                    with self._lock:
                        if result.success:
                            next_item.status = "completed"
                            next_item.progress = 1.0
                            if result.title:
                                next_item.title = result.title
                            next_item.filepath = result.filepath
                            next_item.status_text = "Completed"
                            next_item.error = None
                        elif result.cancelled:
                            next_item.status = "cancelled"
                            next_item.status_text = "Cancelled"
                            next_item.error = None
                        else:
                            next_item.status = "failed"
                            next_item.error = result.error or "Download failed"
                            next_item.status_text = f"Failed: {next_item.error}"
                        self._current_item_id = None
                        self._current_cancel_event = None

                    if on_item_update is not None:
                        on_item_update(next_item)
            finally:
                with self._lock:
                    self._running = False
                    self._stop_requested = False
                    self._current_item_id = None
                    self._current_cancel_event = None
                if on_queue_state is not None:
                    on_queue_state(False)

        self._worker = threading.Thread(target=_worker, daemon=True)
        self._worker.start()
        return True

