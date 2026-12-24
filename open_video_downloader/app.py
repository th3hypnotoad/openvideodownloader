"""Native GTK 4 + Libadwaita GUI for Open Video Downloader."""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from open_video_downloader import APP_ID, APP_NAME, REPO_URL, __author__, __version__
from open_video_downloader.downloader import (
    COOKIE_BROWSERS,
    FORMAT_PRESETS,
    DownloadOptions,
    DownloadProgress,
    DownloadQueueManager,
    DownloadResult,
    MediaInfo,
    QueueItem,
    default_download_dir,
    download_media,
    fetch_thumbnail_png_bytes,
    format_duration,
    has_ffmpeg,
    inspect_url,
    normalize_url,
    parse_url_list,
)

from open_video_downloader.fireworks import ClickEasterEggCounter, FireworksOverlay

APP_CSS = """
.preview-card {
    background-color: alpha(@card_bg_color, 0.95);
    border-radius: 12px;
    padding: 12px;
    border: 1px solid alpha(@borders, 0.7);
}
.thumb-frame {
    border-radius: 8px;
    background-color: alpha(@window_fg_color, 0.08);
}
.progress-caption {
    font-size: 0.9em;
    opacity: 0.8;
}
.queue-row-box {
    padding: 10px 12px;
}
.queue-item-progress {
    min-height: 4px;
}
.batch-textview {
    padding: 10px;
    border-radius: 10px;
    background-color: alpha(@card_bg_color, 0.95);
    border: 1px solid alpha(@borders, 0.8);
}
.easter-egg-icon {
    transition: transform 140ms ease-out;
}
.easter-egg-icon-pop {
    transform: scale(1.12);
}
"""


def _open_directory_only(target: Path) -> None:
    """Open a directory in the user's default file manager."""
    directory = target if target.is_dir() else target.parent
    try:
        Gio.AppInfo.launch_default_for_uri(directory.as_uri(), None)
    except Exception:
        subprocess.Popen(["xdg-open", str(directory)])


def _reveal_via_dbus_or_cli(file_path: Path) -> None:
    """Fallback to org.freedesktop.FileManager1.ShowItems, file manager CLI, or folder open."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.FileManager1",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1",
            "ShowItems",
            GLib.Variant("(ass)", ([file_path.resolve().as_uri()], "")),
            None,
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        )
        return
    except Exception:
        pass

    for binary in ("dolphin", "nautilus", "nemo"):
        if shutil.which(binary):
            try:
                subprocess.Popen([binary, "--select", str(file_path)])
                return
            except Exception:
                pass

    _open_directory_only(file_path)


def _reveal_in_file_manager(path: Path, parent: Gtk.Window | None = None) -> None:
    """Open the file manager with the exact file highlighted/selected when possible."""
    resolved = path.expanduser()
    if resolved.is_dir() or not resolved.exists():
        _open_directory_only(resolved)
        return

    if hasattr(Gtk, "FileLauncher"):
        try:
            launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(resolved)))

            def _on_done(obj: Gtk.FileLauncher, result: Gio.AsyncResult) -> None:
                try:
                    obj.open_containing_folder_finish(result)
                except GLib.Error:
                    _reveal_via_dbus_or_cli(resolved)

            launcher.open_containing_folder(parent, None, _on_done)
            return
        except Exception:
            pass

    _reveal_via_dbus_or_cli(resolved)


@dataclass
class _QueueRowWidgets:
    """UI widget references for an individual row in the download queue."""

    list_row: Gtk.ListBoxRow
    title_label: Gtk.Label
    subtitle_label: Gtk.Label
    progress_bar: Gtk.ProgressBar
    actions_box: Gtk.Box
    last_status: str = ""


class OpenVideoDownloaderWindow(Adw.ApplicationWindow):
    """Main application window for Open Video Downloader."""

    def __init__(self, application: Adw.Application) -> None:
        super().__init__(
            application=application,
            title=APP_NAME,
            default_width=680,
            default_height=660,
        )

        self._output_dir: Path = default_download_dir()
        self._cancel_event: threading.Event | None = None
        self._single_busy: bool = False
        self._active_worker: threading.Thread | None = None
        self._inspect_seq: int = 0
        self._last_inspected: MediaInfo | None = None
        self._history_rows: list[Adw.ActionRow] = []

        self._queue_manager = DownloadQueueManager()
        self._queue_rows: dict[str, _QueueRowWidgets] = {}

        self._build_ui()

    def _build_ui(self) -> None:
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        # Header bar
        header = Adw.HeaderBar()
        title_widget = Adw.WindowTitle(
            title=APP_NAME,
            subtitle="YouTube, Instagram & 1,000+ link-based video sites",
        )
        header.set_title_widget(title_widget)

        about_btn = Gtk.Button(icon_name="help-about-symbolic", tooltip_text="About Open Video Downloader")
        about_btn.connect("clicked", self._on_about_clicked)
        header.pack_end(about_btn)
        toolbar_view.add_top_bar(header)

        # Scrollable centered body
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        toolbar_view.set_content(scrolled)

        clamp = Adw.Clamp(maximum_size=640, tightening_threshold=460)
        scrolled.set_child(clamp)

        main_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=18,
            margin_bottom=24,
            margin_start=16,
            margin_end=16,
        )
        clamp.set_child(main_box)

        # Warning banner if ffmpeg is missing
        if not has_ffmpeg():
            warn_banner = Adw.Banner(
                title="ffmpeg was not found on PATH — merging streams or MP3 conversion may fail.",
                revealed=True,
            )
            main_box.append(warn_banner)

        # 1. Link input group
        self._link_group = Adw.PreferencesGroup(
            title="Video Link",
            description="Paste any supported video or playlist URL.",
        )
        main_box.append(self._link_group)

        self._url_row = Adw.EntryRow(title="URL (YouTube, Instagram, TikTok, Vimeo…)")
        self._url_row.set_show_apply_button(False)
        self._url_row.connect("entry-activated", self._on_url_activated)

        paste_btn = Gtk.Button(icon_name="edit-paste-symbolic", tooltip_text="Paste from clipboard")
        paste_btn.set_valign(Gtk.Align.CENTER)
        paste_btn.add_css_class("flat")
        paste_btn.connect("clicked", self._on_paste_clicked)
        self._url_row.add_suffix(paste_btn)

        self._inspect_btn = Gtk.Button(label="Inspect", tooltip_text="Preview video details")
        self._inspect_btn.set_valign(Gtk.Align.CENTER)
        self._inspect_btn.connect("clicked", self._on_inspect_clicked)
        self._url_row.add_suffix(self._inspect_btn)

        self._quick_enqueue_btn = Gtk.Button(
            icon_name="list-add-symbolic",
            tooltip_text="Add link to download queue",
        )
        self._quick_enqueue_btn.set_valign(Gtk.Align.CENTER)
        self._quick_enqueue_btn.set_visible(False)
        self._quick_enqueue_btn.connect("clicked", self._on_add_to_queue_clicked)
        self._url_row.add_suffix(self._quick_enqueue_btn)

        self._link_group.add(self._url_row)

        # 2. Preview card (hidden until inspection starts/succeeds)
        self._preview_revealer = Gtk.Revealer()
        self._preview_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._preview_revealer.set_reveal_child(False)
        main_box.append(self._preview_revealer)

        preview_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        preview_card.add_css_class("preview-card")
        self._preview_revealer.set_child(preview_card)

        self._thumb_picture = Gtk.Picture()
        self._thumb_picture.set_size_request(160, 90)
        self._thumb_picture.set_content_fit(Gtk.ContentFit.COVER)
        self._thumb_picture.add_css_class("thumb-frame")
        preview_card.append(self._thumb_picture)

        meta_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        meta_box.set_hexpand(True)
        meta_box.set_valign(Gtk.Align.CENTER)
        preview_card.append(meta_box)

        self._preview_title = Gtk.Label(xalign=0, wrap=True, max_width_chars=42)
        self._preview_title.add_css_class("heading")
        meta_box.append(self._preview_title)

        self._preview_subtitle = Gtk.Label(xalign=0, wrap=True)
        self._preview_subtitle.add_css_class("dim-label")
        meta_box.append(self._preview_subtitle)

        self._preview_meta = Gtk.Label(xalign=0, wrap=True)
        self._preview_meta.add_css_class("caption")
        meta_box.append(self._preview_meta)

        # 3. Download options group
        options_group = Adw.PreferencesGroup(title="Download Options")
        main_box.append(options_group)

        # 1) Optional custom output filename
        self._custom_filename_row = Adw.EntryRow(
            title="Custom File Name (Optional — leave blank for video title)",
        )
        self._custom_filename_row.set_show_apply_button(False)
        clear_name_btn = Gtk.Button(
            icon_name="edit-clear-symbolic",
            tooltip_text="Clear custom file name",
        )
        clear_name_btn.set_valign(Gtk.Align.CENTER)
        clear_name_btn.add_css_class("flat")
        clear_name_btn.set_visible(False)
        clear_name_btn.connect("clicked", lambda *_: self._custom_filename_row.set_text(""))
        self._custom_filename_row.add_suffix(clear_name_btn)
        self._custom_filename_row.connect(
            "changed",
            lambda row: clear_name_btn.set_visible(bool(row.get_text().strip())),
        )
        options_group.add(self._custom_filename_row)

        # 2) Format preset dropdown
        format_labels = Gtk.StringList.new([p.label for p in FORMAT_PRESETS])
        self._format_row = Adw.ComboRow(
            title="Format & Quality",
            subtitle="MP4 presets merge best video + audio with ffmpeg",
            model=format_labels,
        )
        self._format_row.set_selected(0)
        options_group.add(self._format_row)

        # 3) Output folder selector
        self._folder_row = Adw.ActionRow(
            title="Save Folder",
            subtitle=str(self._output_dir),
        )
        browse_btn = Gtk.Button(label="Choose…")
        browse_btn.set_valign(Gtk.Align.CENTER)
        browse_btn.connect("clicked", self._on_choose_folder_clicked)
        self._folder_row.add_suffix(browse_btn)

        open_dir_btn = Gtk.Button(
            icon_name="folder-open-symbolic",
            tooltip_text="Open download folder",
        )
        open_dir_btn.set_valign(Gtk.Align.CENTER)
        open_dir_btn.add_css_class("flat")
        open_dir_btn.connect("clicked", lambda *_: _open_directory_only(self._output_dir))
        self._folder_row.add_suffix(open_dir_btn)
        options_group.add(self._folder_row)

        # 4) Collapsible "More Options" dropdown for secondary settings
        self._more_options_row = Adw.ExpanderRow(
            title="More Options",
            subtitle="Cookies, playlist, metadata, folder reveal, and queue mode",
        )
        self._more_options_row.set_expanded(False)
        options_group.add(self._more_options_row)

        # Browser cookies dropdown
        cookie_labels = Gtk.StringList.new([label for _, label in COOKIE_BROWSERS])
        self._cookies_row = Adw.ComboRow(
            title="Browser Cookies",
            subtitle="Use a logged-in browser for private or Instagram links",
            model=cookie_labels,
        )
        self._cookies_row.set_selected(0)
        self._more_options_row.add_row(self._cookies_row)

        # Playlist toggle
        self._playlist_row = Adw.SwitchRow(
            title="Download Entire Playlist",
            subtitle="Off downloads only the single linked video",
        )
        self._playlist_row.set_active(False)
        self._more_options_row.add_row(self._playlist_row)

        # Metadata toggle
        self._metadata_row = Adw.SwitchRow(
            title="Embed Metadata",
            subtitle="Write title, uploader, and source info into the file",
        )
        self._metadata_row.set_active(True)
        self._more_options_row.add_row(self._metadata_row)

        # Auto-reveal downloaded file toggle (OFF by default)
        self._reveal_after_row = Adw.SwitchRow(
            title="Show in Folder After Download",
            subtitle="Automatically open your file manager with the downloaded file selected",
        )
        self._reveal_after_row.set_active(False)
        self._more_options_row.add_row(self._reveal_after_row)

        # Optional multi-link queue mode toggle (OFF by default)
        self._queue_mode_row = Adw.SwitchRow(
            title="Multi-Link Queue Mode",
            subtitle="Queue multiple links and download them one by one",
        )
        self._queue_mode_row.set_active(False)
        self._queue_mode_row.connect("notify::active", self._on_queue_mode_toggled)
        self._more_options_row.add_row(self._queue_mode_row)

        # 4. Primary actions + progress
        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        actions_box.set_halign(Gtk.Align.CENTER)
        main_box.append(actions_box)

        self._add_queue_btn = Gtk.Button(label="Add to Queue")
        self._add_queue_btn.add_css_class("pill")
        self._add_queue_btn.set_size_request(145, 42)
        self._add_queue_btn.set_visible(False)
        self._add_queue_btn.connect("clicked", self._on_add_to_queue_clicked)
        actions_box.append(self._add_queue_btn)

        self._download_btn = Gtk.Button(label="Download")
        self._download_btn.add_css_class("suggested-action")
        self._download_btn.add_css_class("pill")
        self._download_btn.set_size_request(180, 42)
        self._download_btn.connect("clicked", self._on_primary_download_clicked)
        actions_box.append(self._download_btn)

        self._cancel_btn = Gtk.Button(label="Cancel")
        self._cancel_btn.add_css_class("destructive-action")
        self._cancel_btn.add_css_class("pill")
        self._cancel_btn.set_size_request(125, 42)
        self._cancel_btn.set_visible(False)
        self._cancel_btn.connect("clicked", self._on_cancel_clicked)
        actions_box.append(self._cancel_btn)

        progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        main_box.append(progress_box)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_fraction(0.0)
        self._progress_bar.set_visible(False)
        progress_box.append(self._progress_bar)

        self._status_label = Gtk.Label(label="Ready to download.", xalign=0.5, wrap=True)
        self._status_label.add_css_class("progress-caption")
        progress_box.append(self._status_label)

        # 5. Optional Multi-Link Download Queue section (revealed only when Queue Mode is ON)
        self._queue_revealer = Gtk.Revealer()
        self._queue_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._queue_revealer.set_reveal_child(False)
        main_box.append(self._queue_revealer)

        queue_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._queue_revealer.set_child(queue_container)

        queue_header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        queue_container.append(queue_header_box)

        queue_title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        queue_title_box.set_hexpand(True)
        queue_header_box.append(queue_title_box)

        queue_heading = Gtk.Label(label="Download Queue", xalign=0)
        queue_heading.add_css_class("title-4")
        queue_title_box.append(queue_heading)

        self._queue_summary_label = Gtk.Label(label="No links queued yet.", xalign=0)
        self._queue_summary_label.add_css_class("dim-label")
        self._queue_summary_label.add_css_class("caption")
        queue_title_box.append(self._queue_summary_label)

        self._paste_list_btn = Gtk.Button(label="Paste List…", tooltip_text="Add multiple URLs at once")
        self._paste_list_btn.set_valign(Gtk.Align.CENTER)
        self._paste_list_btn.connect("clicked", self._on_open_batch_dialog)
        queue_header_box.append(self._paste_list_btn)

        self._retry_failed_btn = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text="Retry failed or cancelled items",
        )
        self._retry_failed_btn.set_valign(Gtk.Align.CENTER)
        self._retry_failed_btn.set_sensitive(False)
        self._retry_failed_btn.connect("clicked", self._on_retry_failed_clicked)
        queue_header_box.append(self._retry_failed_btn)

        self._clear_done_btn = Gtk.Button(
            icon_name="edit-clear-all-symbolic",
            tooltip_text="Clear finished items",
        )
        self._clear_done_btn.set_valign(Gtk.Align.CENTER)
        self._clear_done_btn.set_sensitive(False)
        self._clear_done_btn.connect("clicked", self._on_clear_finished_clicked)
        queue_header_box.append(self._clear_done_btn)

        self._queue_listbox = Gtk.ListBox()
        self._queue_listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self._queue_listbox.add_css_class("boxed-list")
        queue_container.append(self._queue_listbox)

        self._queue_empty_row = Adw.ActionRow(
            title="Queue is empty",
            subtitle="Add a link above or click Paste List… to queue multiple URLs.",
        )
        self._queue_listbox.append(self._queue_empty_row)

        # 6. Recent downloads history (single-link mode)
        self._history_group = Adw.PreferencesGroup(
            title="Recent Downloads",
            description="Files downloaded during this session.",
        )
        self._history_group.set_visible(False)
        main_box.append(self._history_group)

    # --- Helpers ---

    def _show_toast(
        self,
        message: str,
        *,
        button_label: str | None = None,
        on_button_clicked: object = None,
    ) -> None:
        toast = Adw.Toast.new(message)
        if button_label and callable(on_button_clicked):
            toast.set_button_label(button_label)
            toast.connect("button-clicked", lambda *_: on_button_clicked())
        self._toast_overlay.add_toast(toast)

    def _is_queue_mode(self) -> bool:
        return self._queue_mode_row.get_active()

    def _selected_preset_id(self) -> str:
        idx = self._format_row.get_selected()
        if 0 <= idx < len(FORMAT_PRESETS):
            return FORMAT_PRESETS[idx].id
        return FORMAT_PRESETS[0].id

    def _selected_cookie_browser(self) -> str | None:
        idx = self._cookies_row.get_selected()
        if 0 <= idx < len(COOKIE_BROWSERS):
            return COOKIE_BROWSERS[idx][0]
        return None

    def _build_options_for_url(
        self,
        url: str,
        *,
        allow_custom_filename: bool = True,
    ) -> DownloadOptions:
        custom_name = self._custom_filename_row.get_text().strip() if allow_custom_filename else ""
        return DownloadOptions(
            url=url,
            output_dir=self._output_dir,
            preset_id=self._selected_preset_id(),
            cookies_from_browser=self._selected_cookie_browser(),
            allow_playlist=self._playlist_row.get_active(),
            embed_metadata=self._metadata_row.get_active(),
            custom_filename=custom_name or None,
        )

    def _set_single_busy(self, busy: bool) -> None:
        self._single_busy = busy
        self._download_btn.set_sensitive(not busy)
        self._inspect_btn.set_sensitive(not busy)
        self._url_row.set_sensitive(not busy)
        self._format_row.set_sensitive(not busy)
        self._custom_filename_row.set_sensitive(not busy)
        self._cookies_row.set_sensitive(not busy)
        self._playlist_row.set_sensitive(not busy)
        self._metadata_row.set_sensitive(not busy)
        self._queue_mode_row.set_sensitive(not busy)
        self._cancel_btn.set_label("Cancel")
        self._cancel_btn.set_visible(busy)
        self._cancel_btn.set_sensitive(True)
        self._progress_bar.set_visible(busy)

    def _refresh_queue_controls(self) -> None:
        items = self._queue_manager.items()
        running = self._queue_manager.is_running
        pending = sum(1 for it in items if it.status == "pending")
        completed = sum(1 for it in items if it.status == "completed")
        failed = sum(1 for it in items if it.status in {"failed", "cancelled"})
        finished = completed + failed

        if not items:
            self._queue_summary_label.set_text("No links queued yet.")
        else:
            parts: list[str] = [f"{len(items)} total"]
            if pending:
                parts.append(f"{pending} pending")
            if completed:
                parts.append(f"{completed} done")
            if failed:
                parts.append(f"{failed} failed/cancelled")
            self._queue_summary_label.set_text(" • ".join(parts))

        self._queue_empty_row.set_visible(len(items) == 0)
        self._retry_failed_btn.set_sensitive(failed > 0)
        self._clear_done_btn.set_sensitive(finished > 0)

        if self._is_queue_mode():
            self._queue_mode_row.set_sensitive(not running)
            self._download_btn.set_label("Start Queue" if not running else "Queue Running…")
            self._download_btn.set_sensitive(not running)
            self._cancel_btn.set_label("Stop Queue")
            self._cancel_btn.set_visible(running)
            if not running:
                self._cancel_btn.set_sensitive(True)
            self._progress_bar.set_visible(running)

            if running and items:
                done_count = sum(
                    1 for it in items if it.status in {"completed", "failed", "cancelled"}
                )
                active = next(
                    (it for it in items if it.status in {"downloading", "processing"}),
                    None,
                )
                active_frac = active.progress if active else 0.0
                overall = min(1.0, (done_count + active_frac) / max(1, len(items)))
                self._progress_bar.set_fraction(overall)
                current_idx = min(done_count + 1, len(items))
                if active:
                    self._status_label.set_text(
                        f"Queue ({current_idx}/{len(items)}): {active.status_text}"
                    )

    # --- Mode toggle ---

    def _on_queue_mode_toggled(self, switch_row: Adw.SwitchRow, _param: object) -> None:
        enabled = switch_row.get_active()
        self._queue_revealer.set_reveal_child(enabled)
        self._quick_enqueue_btn.set_visible(enabled)
        self._add_queue_btn.set_visible(enabled)

        if enabled:
            self._link_group.set_description(
                "Add one link at a time or click Paste List… to queue multiple URLs."
            )
            self._history_group.set_visible(False)
            self._refresh_queue_controls()
        else:
            self._link_group.set_description("Paste any supported video or playlist URL.")
            self._download_btn.set_label("Download")
            self._download_btn.set_sensitive(not self._single_busy)
            self._cancel_btn.set_label("Cancel")
            self._cancel_btn.set_visible(self._single_busy)
            self._progress_bar.set_visible(self._single_busy)
            if self._history_rows:
                self._history_group.set_visible(True)

    # --- Event handlers ---

    def _on_about_clicked(self, _btn: Gtk.Button) -> None:
        profile_url = f"https://github.com/{__author__}"
        dialog = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ID,
            developer_name=__author__,
            version=__version__,
            website=REPO_URL,
            issue_url=f"{REPO_URL}/issues",
            copyright=f"© 2026 {__author__}",
            license_type=Gtk.License.MIT_X11,
        )
        dialog.present(self)
        self._linkify_about_developer_label(dialog, __author__, profile_url)
        self._attach_about_easter_egg(dialog)

    @staticmethod
    def _find_widget(root: Gtk.Widget, predicate: object) -> Gtk.Widget | None:
        if predicate(root):
            return root
        child = root.get_first_child()
        while child is not None:
            found = OpenVideoDownloaderWindow._find_widget(child, predicate)
            if found is not None:
                return found
            child = child.get_next_sibling()
        return None

    @staticmethod
    def _attach_about_easter_egg(dialog: Adw.AboutDialog) -> None:
        """Attach a 5-click fireworks Easter egg to the app icon inside Adw.AboutDialog."""
        toast_overlay = OpenVideoDownloaderWindow._find_widget(
            dialog,
            lambda w: isinstance(w, Adw.ToastOverlay),
        )
        icon_image = OpenVideoDownloaderWindow._find_widget(
            dialog,
            lambda w: isinstance(w, Gtk.Image) and w.get_icon_name() == APP_ID,
        )
        if not isinstance(toast_overlay, Adw.ToastOverlay) or not isinstance(icon_image, Gtk.Image):
            return

        inner_child = toast_overlay.get_child()
        if inner_child is None:
            return

        overlay = Gtk.Overlay()
        fireworks = FireworksOverlay()
        toast_overlay.set_child(None)
        overlay.set_child(inner_child)
        overlay.add_overlay(fireworks)
        toast_overlay.set_child(overlay)

        counter = ClickEasterEggCounter()
        icon_image.add_css_class("easter-egg-icon")
        click = Gtk.GestureClick()
        click.set_button(1)

        def _on_icon_clicked(_gesture: Gtk.GestureClick, _n_press: int, _x: float, _y: float) -> None:
            icon_image.add_css_class("easter-egg-icon-pop")
            GLib.timeout_add(140, lambda: (icon_image.remove_css_class("easter-egg-icon-pop"), False)[1])

            message = counter.record_click()
            if message is not None:
                fireworks.launch_show()
                toast = Adw.Toast.new(message)
                toast.set_timeout(3)
                toast_overlay.add_toast(toast)

        click.connect("released", _on_icon_clicked)
        icon_image.add_controller(click)
        dialog.connect("closed", lambda *_: fireworks.stop())

    @staticmethod
    def _linkify_about_developer_label(
        widget: Gtk.Widget,
        developer_name: str,
        url: str,
    ) -> bool:
        """Turn the developer name label in Adw.AboutDialog into a clickable GitHub link."""
        if isinstance(widget, Gtk.Label) and widget.get_text() == developer_name:
            escaped_url = GLib.markup_escape_text(url)
            escaped_name = GLib.markup_escape_text(developer_name)
            widget.set_markup(
                f'<a href="{escaped_url}" title="{escaped_url}">{escaped_name}</a>'
            )
            return True
        child = widget.get_first_child()
        while child is not None:
            if OpenVideoDownloaderWindow._linkify_about_developer_label(
                child, developer_name, url
            ):
                return True
            child = child.get_next_sibling()
        return False

    def _on_url_activated(self, _widget: Gtk.Widget) -> None:
        if self._is_queue_mode():
            self._on_add_to_queue_clicked(None)
        else:
            self._on_inspect_clicked(_widget)

    def _on_paste_clicked(self, _btn: Gtk.Button) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        clipboard = display.get_clipboard()
        clipboard.read_text_async(None, self._on_clipboard_text_ready)

    def _on_clipboard_text_ready(self, clipboard: Gdk.Clipboard, result: Gio.AsyncResult) -> None:
        try:
            text = clipboard.read_text_finish(result)
        except Exception:
            text = None
        if not text or not text.strip():
            self._show_toast("Clipboard does not contain text.")
            return

        if self._is_queue_mode():
            valid_urls, _invalid = parse_url_list(text)
            if len(valid_urls) > 1:
                self._enqueue_urls(valid_urls)
                return

        self._url_row.set_text(text.strip())
        self._show_toast("Link pasted from clipboard.")

    def _on_choose_folder_clicked(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title="Choose Download Folder")
        dialog.set_initial_folder(Gio.File.new_for_path(str(self._output_dir)))
        dialog.select_folder(self, None, self._on_folder_selected)

    def _on_folder_selected(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is not None and folder.get_path():
            self._output_dir = Path(folder.get_path())
            self._folder_row.set_subtitle(str(self._output_dir))

    def _on_inspect_clicked(self, _widget: Gtk.Widget) -> None:
        raw_url = self._url_row.get_text()
        try:
            url = normalize_url(raw_url)
        except ValueError as exc:
            self._show_toast(str(exc))
            return

        self._inspect_seq += 1
        seq = self._inspect_seq
        cookies = self._selected_cookie_browser()
        allow_playlist = self._playlist_row.get_active()

        self._inspect_btn.set_sensitive(False)
        self._status_label.set_text("Inspecting link…")

        def _worker() -> None:
            try:
                info = inspect_url(
                    url,
                    cookies_from_browser=cookies,
                    allow_playlist=allow_playlist,
                )
                thumb_bytes: bytes | None = None
                if info.thumbnail_url:
                    try:
                        thumb_bytes = fetch_thumbnail_png_bytes(info.thumbnail_url)
                    except Exception:
                        thumb_bytes = None
                GLib.idle_add(self._apply_inspection_result, seq, info, thumb_bytes, None)
            except Exception as exc:
                GLib.idle_add(self._apply_inspection_result, seq, None, None, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_inspection_result(
        self,
        seq: int,
        info: MediaInfo | None,
        thumb_bytes: bytes | None,
        error: str | None,
    ) -> bool:
        if seq != self._inspect_seq:
            return False

        self._inspect_btn.set_sensitive(True)
        if error or info is None:
            self._last_inspected = None
            self._preview_revealer.set_reveal_child(False)
            self._status_label.set_text("Inspection failed.")
            self._show_toast(f"Could not inspect link: {error or 'Unknown error'}")
            return False

        self._last_inspected = info
        self._preview_title.set_text(info.title)
        self._preview_subtitle.set_text(f"{info.uploader} • {info.extractor}")
        if info.is_playlist:
            count_text = f"{info.entry_count} items" if info.entry_count is not None else "Playlist"
            self._preview_meta.set_text(f"Playlist ({count_text})")
        else:
            self._preview_meta.set_text(f"Duration: {format_duration(info.duration)}")

        if thumb_bytes:
            try:
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(thumb_bytes))
                self._thumb_picture.set_paintable(texture)
            except Exception:
                self._thumb_picture.set_paintable(None)
        else:
            self._thumb_picture.set_paintable(None)

        self._preview_revealer.set_reveal_child(True)
        self._status_label.set_text("Ready to download.")
        return False

    # --- Queue operations ---

    def _enqueue_urls(
        self,
        urls: list[str],
        titles: dict[str, str] | None = None,
    ) -> list[QueueItem]:
        allow_custom = len(urls) == 1
        options_list = [
            self._build_options_for_url(u, allow_custom_filename=allow_custom)
            for u in urls
        ]
        added = self._queue_manager.enqueue(options_list, titles=titles)
        if allow_custom and self._custom_filename_row.get_text().strip():
            self._custom_filename_row.set_text("")
        for item in added:
            self._create_queue_row(item)
        self._refresh_queue_controls()
        if len(added) == 1:
            self._show_toast("Added link to queue.")
        elif len(added) > 1:
            self._show_toast(f"Added {len(added)} links to queue.")
        return added

    def _on_add_to_queue_clicked(self, _btn: Gtk.Button | None) -> None:
        raw_text = self._url_row.get_text().strip()
        if not raw_text:
            self._show_toast("Enter a video URL first, or click Paste List…")
            return

        valid_urls, invalid = parse_url_list(raw_text)
        if not valid_urls:
            self._show_toast("Please enter a valid http:// or https:// link.")
            return

        titles: dict[str, str] = {}
        if self._last_inspected and self._last_inspected.url in valid_urls:
            titles[self._last_inspected.url] = self._last_inspected.title

        self._enqueue_urls(valid_urls, titles=titles)
        self._url_row.set_text("")
        self._last_inspected = None
        self._preview_revealer.set_reveal_child(False)
        if invalid:
            self._show_toast(f"Skipped {len(invalid)} invalid entry(ies).")

    def _on_open_batch_dialog(self, _btn: Gtk.Button) -> None:
        dialog = Adw.Dialog(
            title="Add Multiple Links",
            content_width=520,
            content_height=380,
        )

        toolbar_view = Adw.ToolbarView()
        dialog.set_child(toolbar_view)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)

        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            margin_top=12,
            margin_bottom=16,
            margin_start=16,
            margin_end=16,
        )
        toolbar_view.set_content(content)

        hint = Gtk.Label(
            label="Paste one link per line (YouTube, Instagram, TikTok, Vimeo, etc.). Current format & folder options will apply.",
            xalign=0,
            wrap=True,
        )
        hint.add_css_class("dim-label")
        content.append(hint)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_min_content_height(180)
        content.append(scrolled)

        text_view = Gtk.TextView()
        text_view.set_wrap_mode(Gtk.WrapMode.CHAR)
        text_view.add_css_class("batch-textview")
        scrolled.set_child(text_view)
        text_buffer = text_view.get_buffer()

        footer_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        content.append(footer_box)

        count_label = Gtk.Label(label="0 valid links", xalign=0)
        count_label.set_hexpand(True)
        count_label.add_css_class("caption")
        count_label.add_css_class("dim-label")
        footer_box.append(count_label)

        paste_btn = Gtk.Button(label="Paste")
        footer_box.append(paste_btn)

        add_btn = Gtk.Button(label="Add to Queue")
        add_btn.add_css_class("suggested-action")
        add_btn.set_sensitive(False)
        footer_box.append(add_btn)

        def _get_text() -> str:
            start, end = text_buffer.get_bounds()
            return text_buffer.get_text(start, end, False)

        def _update_count(*_args: object) -> None:
            valid, invalid = parse_url_list(_get_text())
            if invalid:
                count_label.set_text(f"{len(valid)} valid • {len(invalid)} skipped")
            else:
                suffix = "link" if len(valid) == 1 else "links"
                count_label.set_text(f"{len(valid)} valid {suffix}")
            add_btn.set_sensitive(len(valid) > 0)

        text_buffer.connect("changed", _update_count)

        def _on_paste(_b: Gtk.Button) -> None:
            display = Gdk.Display.get_default()
            if display is None:
                return
            clipboard = display.get_clipboard()

            def _ready(cb: Gdk.Clipboard, res: Gio.AsyncResult) -> None:
                try:
                    pasted = cb.read_text_finish(res)
                except Exception:
                    pasted = None
                if pasted:
                    existing = _get_text().strip()
                    combined = f"{existing}\n{pasted.strip()}" if existing else pasted.strip()
                    text_buffer.set_text(combined)

            clipboard.read_text_async(None, _ready)

        paste_btn.connect("clicked", _on_paste)

        def _on_confirm(_b: Gtk.Button) -> None:
            valid, invalid = parse_url_list(_get_text())
            if valid:
                self._enqueue_urls(valid)
                if invalid:
                    self._show_toast(f"Added {len(valid)} links ({len(invalid)} invalid skipped).")
            dialog.close()

        add_btn.connect("clicked", _on_confirm)
        dialog.present(self)

    def _create_queue_row(self, item: QueueItem) -> None:
        list_row = Gtk.ListBoxRow()
        list_row.set_activatable(False)

        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        outer.add_css_class("queue-row-box")
        list_row.set_child(outer)

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        text_col.set_hexpand(True)
        outer.append(text_col)

        title_label = Gtk.Label(
            label=item.display_title,
            xalign=0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
        )
        title_label.add_css_class("heading")
        text_col.append(title_label)

        subtitle_label = Gtk.Label(
            label=f"{item.preset_label} • {item.status_text}",
            xalign=0,
            ellipsize=Pango.EllipsizeMode.END,
            single_line_mode=True,
        )
        subtitle_label.add_css_class("caption")
        subtitle_label.add_css_class("dim-label")
        text_col.append(subtitle_label)

        progress_bar = Gtk.ProgressBar()
        progress_bar.add_css_class("queue-item-progress")
        progress_bar.set_visible(False)
        text_col.append(progress_bar)

        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        actions_box.set_valign(Gtk.Align.CENTER)
        outer.append(actions_box)

        widgets = _QueueRowWidgets(
            list_row=list_row,
            title_label=title_label,
            subtitle_label=subtitle_label,
            progress_bar=progress_bar,
            actions_box=actions_box,
        )
        self._queue_rows[item.id] = widgets
        self._queue_listbox.append(list_row)
        self._update_queue_row(item)

    def _update_queue_row(self, item: QueueItem) -> None:
        widgets = self._queue_rows.get(item.id)
        if widgets is None:
            return

        widgets.title_label.set_text(item.display_title)
        widgets.subtitle_label.set_text(f"{item.preset_label} • {item.status_text}")

        active = item.status in {"downloading", "processing"}
        widgets.progress_bar.set_visible(active)
        if active:
            widgets.progress_bar.set_fraction(item.progress)

        if widgets.last_status != item.status:
            widgets.last_status = item.status
            child = widgets.actions_box.get_first_child()
            while child is not None:
                nxt = child.get_next_sibling()
                widgets.actions_box.remove(child)
                child = nxt

            if item.status == "pending":
                rm_btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove from queue")
                rm_btn.add_css_class("flat")
                rm_btn.connect("clicked", lambda _b, iid=item.id: self._remove_queue_item(iid))
                widgets.actions_box.append(rm_btn)
            elif active:
                skip_btn = Gtk.Button(icon_name="process-stop-symbolic", tooltip_text="Skip this download")
                skip_btn.add_css_class("flat")
                skip_btn.connect("clicked", lambda *_: self._queue_manager.cancel_current())
                widgets.actions_box.append(skip_btn)
            elif item.status == "completed":
                target = item.filepath or item.options.output_dir
                open_btn = Gtk.Button(
                    icon_name="folder-open-symbolic",
                    tooltip_text="Show file in folder",
                )
                open_btn.add_css_class("flat")
                open_btn.connect("clicked", lambda _b, p=target: _reveal_in_file_manager(p, self))
                widgets.actions_box.append(open_btn)
            else:
                retry_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Retry download")
                retry_btn.add_css_class("flat")
                retry_btn.connect("clicked", lambda _b, iid=item.id: self._retry_queue_item(iid))
                widgets.actions_box.append(retry_btn)

                rm_btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove from queue")
                rm_btn.add_css_class("flat")
                rm_btn.connect("clicked", lambda _b, iid=item.id: self._remove_queue_item(iid))
                widgets.actions_box.append(rm_btn)

    def _remove_queue_item(self, item_id: str) -> None:
        if self._queue_manager.remove_item(item_id):
            widgets = self._queue_rows.pop(item_id, None)
            if widgets is not None:
                self._queue_listbox.remove(widgets.list_row)
            self._refresh_queue_controls()

    def _retry_queue_item(self, item_id: str) -> None:
        if self._queue_manager.retry_item(item_id):
            item = next((it for it in self._queue_manager.items() if it.id == item_id), None)
            if item is not None:
                self._update_queue_row(item)
            self._refresh_queue_controls()

    def _on_retry_failed_clicked(self, _btn: Gtk.Button) -> None:
        count = self._queue_manager.retry_failed()
        if count:
            for item in self._queue_manager.items():
                self._update_queue_row(item)
            self._refresh_queue_controls()
            self._show_toast(f"Re-queued {count} item(s).")

    def _on_clear_finished_clicked(self, _btn: Gtk.Button) -> None:
        removed = self._queue_manager.clear_finished()
        if removed:
            live_ids = {it.id for it in self._queue_manager.items()}
            for item_id in list(self._queue_rows):
                if item_id not in live_ids:
                    widgets = self._queue_rows.pop(item_id)
                    self._queue_listbox.remove(widgets.list_row)
            self._refresh_queue_controls()

    def _start_queue(self) -> None:
        started = self._queue_manager.start(
            on_item_update=lambda item: GLib.idle_add(self._on_queue_item_updated, item),
            on_queue_state=lambda running: GLib.idle_add(self._on_queue_state_changed, running),
        )
        if not started:
            self._show_toast("No pending links in the queue.")

    def _on_queue_item_updated(self, item: QueueItem) -> bool:
        self._update_queue_row(item)
        self._refresh_queue_controls()
        return False

    def _on_queue_state_changed(self, running: bool) -> bool:
        self._refresh_queue_controls()
        if running:
            self._status_label.set_text("Starting queue…")
        else:
            items = self._queue_manager.items()
            completed = sum(1 for it in items if it.status == "completed")
            failed = sum(1 for it in items if it.status == "failed")
            cancelled = sum(1 for it in items if it.status == "cancelled")
            summary = f"Queue finished — {completed} completed"
            if failed:
                summary += f", {failed} failed"
            if cancelled:
                summary += f", {cancelled} cancelled"
            self._status_label.set_text(summary + ".")
            last_completed = next(
                (it for it in reversed(items) if it.status == "completed"),
                None,
            )
            reveal_target = (
                (last_completed.filepath or last_completed.options.output_dir)
                if last_completed is not None
                else None
            )
            if reveal_target is not None:
                self._show_toast(
                    summary,
                    button_label="Show in Folder",
                    on_button_clicked=lambda p=reveal_target: _reveal_in_file_manager(p, self),
                )
                if self._reveal_after_row.get_active():
                    _reveal_in_file_manager(reveal_target, self)
            else:
                self._show_toast(summary)
        return False

    # --- Primary Download / Cancel handlers ---

    def _on_primary_download_clicked(self, _btn: Gtk.Button) -> None:
        if self._is_queue_mode():
            # Convenience: if user typed a URL in the box before clicking Start Queue, enqueue it too.
            raw_text = self._url_row.get_text().strip()
            if raw_text:
                valid_urls, _invalid = parse_url_list(raw_text)
                if valid_urls:
                    titles: dict[str, str] = {}
                    if self._last_inspected and self._last_inspected.url in valid_urls:
                        titles[self._last_inspected.url] = self._last_inspected.title
                    self._enqueue_urls(valid_urls, titles=titles)
                    self._url_row.set_text("")
                    self._last_inspected = None
                    self._preview_revealer.set_reveal_child(False)
                elif self._queue_manager.pending_count() == 0:
                    self._show_toast("Please enter a valid http:// or https:// link.")
                    return

            if self._queue_manager.pending_count() == 0:
                self._show_toast("Add at least one link to the queue first.")
                return
            self._start_queue()
            return

        # Default single-link download behavior
        raw_url = self._url_row.get_text()
        try:
            url = normalize_url(raw_url)
        except ValueError as exc:
            self._show_toast(str(exc))
            return

        options = self._build_options_for_url(url)

        self._cancel_event = threading.Event()
        self._set_single_busy(True)
        self._progress_bar.set_fraction(0.0)
        self._status_label.set_text("Starting download…")

        def _on_progress(progress: DownloadProgress) -> None:
            GLib.idle_add(self._apply_progress, progress)

        def _worker() -> None:
            result = download_media(
                options,
                on_progress=_on_progress,
                cancel_event=self._cancel_event,
            )
            GLib.idle_add(self._apply_download_result, result, options.output_dir)

        self._active_worker = threading.Thread(target=_worker, daemon=True)
        self._active_worker.start()

    def _on_cancel_clicked(self, _btn: Gtk.Button) -> None:
        if self._is_queue_mode() and self._queue_manager.is_running:
            self._queue_manager.stop_all()
            self._cancel_btn.set_sensitive(False)
            self._status_label.set_text("Stopping queue…")
            return

        if self._cancel_event is not None:
            self._cancel_event.set()
            self._cancel_btn.set_sensitive(False)
            self._status_label.set_text("Cancelling…")

    def _apply_progress(self, progress: DownloadProgress) -> bool:
        if progress.status == "starting":
            self._progress_bar.pulse()
        else:
            self._progress_bar.set_fraction(progress.percent)
        if progress.message:
            self._status_label.set_text(progress.message)
        return False

    def _apply_download_result(self, result: DownloadResult, output_dir: Path) -> bool:
        self._set_single_busy(False)
        self._cancel_event = None

        if result.success:
            target = result.filepath or output_dir
            self._progress_bar.set_fraction(1.0)
            self._status_label.set_text(f"Saved: {result.title}")
            self._show_toast(
                "Download complete!",
                button_label="Show in Folder",
                on_button_clicked=lambda p=target: _reveal_in_file_manager(p, self),
            )
            self._add_history_entry(result.title, target)
            if self._reveal_after_row.get_active():
                _reveal_in_file_manager(target, self)
        elif result.cancelled:
            self._status_label.set_text("Download cancelled.")
            self._show_toast("Download cancelled.")
        else:
            self._status_label.set_text("Download failed.")
            self._show_toast(f"Download error: {result.error or 'Unknown error'}")
        return False

    def _add_history_entry(self, title: str, target_path: Path) -> None:
        if not self._is_queue_mode():
            self._history_group.set_visible(True)
        row = Adw.ActionRow(
            title=title,
            subtitle=str(target_path),
        )
        open_btn = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Show file in folder")
        open_btn.set_valign(Gtk.Align.CENTER)
        open_btn.add_css_class("flat")
        open_btn.connect("clicked", lambda _b, p=target_path: _reveal_in_file_manager(p, self))
        row.add_suffix(open_btn)
        self._history_group.add(row)
        self._history_rows.append(row)


class OpenVideoDownloaderApplication(Adw.Application):
    """Main Adwaita application."""

    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
        )

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_string(APP_CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
            assets_dir = Path(__file__).resolve().parent.parent / "assets"
            if assets_dir.is_dir():
                Gtk.IconTheme.get_for_display(display).add_search_path(str(assets_dir))
            Gtk.Window.set_default_icon_name(APP_ID)

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = OpenVideoDownloaderWindow(self)
        win.present()


def main(argv: list[str] | None = None) -> int:
    """Launch the Open Video Downloader desktop application."""
    app = OpenVideoDownloaderApplication()
    return app.run(sys.argv if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
