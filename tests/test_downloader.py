"""Unit tests for the Open Video Downloader backend."""

from __future__ import annotations

import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from open_video_downloader.downloader import (
    DownloadOptions,
    DownloadProgress,
    DownloadQueueManager,
    DownloadResult,
    build_ydl_options,
    download_media,
    format_bytes,
    format_duration,
    format_speed,
    normalize_url,
    parse_progress_dict,
    parse_url_list,
    sanitize_filename_stem,
)


class DownloaderTests(unittest.TestCase):
    def test_normalize_url_accepts_http_and_https(self) -> None:
        self.assertEqual(
            normalize_url("  https://www.youtube.com/watch?v=dQw4w9WgXcQ  "),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        self.assertEqual(
            normalize_url("http://example.com/video"),
            "http://example.com/video",
        )

    def test_normalize_url_rejects_invalid_inputs(self) -> None:
        for bad in ["", "   ", "not-a-url", "ftp://example.com/file.mp4", "https://"]:
            with self.assertRaises(ValueError):
                normalize_url(bad)

    def test_format_helpers(self) -> None:
        self.assertEqual(format_duration(None), "Unknown length")
        self.assertEqual(format_duration(65), "1:05")
        self.assertEqual(format_duration(3661), "1:01:01")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1024 * 1024 * 2.5), "2.5 MB")
        self.assertEqual(format_speed(1024 * 512), "512.0 KB/s")
        self.assertEqual(format_speed(None), "")

    def test_build_ydl_options_video_preset(self) -> None:
        opts = DownloadOptions(
            url="https://www.instagram.com/reel/abc123/",
            output_dir=Path("/tmp/downloads"),
            preset_id="best_mp4",
            cookies_from_browser="firefox",
            allow_playlist=False,
            embed_metadata=True,
        )
        ydl = build_ydl_options(opts)
        self.assertEqual(ydl["merge_output_format"], "mp4")
        self.assertTrue(ydl["noplaylist"])
        self.assertEqual(ydl["cookiesfrombrowser"], ("firefox",))
        self.assertTrue(ydl["outtmpl"].startswith("/tmp/downloads/"))
        self.assertEqual(ydl["postprocessors"], [{"key": "FFmpegMetadata"}])

    def test_sanitize_filename_stem_and_custom_outtmpl(self) -> None:
        self.assertEqual(sanitize_filename_stem("  My Clip.mp4  "), "My Clip")
        self.assertEqual(sanitize_filename_stem("bad/name:here?.mp3"), "bad_name_here_")
        self.assertEqual(sanitize_filename_stem("   "), "")

        single_opts = DownloadOptions(
            url="https://youtu.be/abc123",
            output_dir=Path("/tmp/videos"),
            custom_filename="100% Cool Clip.mp4",
            allow_playlist=False,
        )
        single_ydl = build_ydl_options(single_opts)
        self.assertEqual(single_ydl["outtmpl"], "/tmp/videos/100%% Cool Clip.%(ext)s")

        playlist_opts = DownloadOptions(
            url="https://youtu.be/abc123",
            output_dir=Path("/tmp/videos"),
            custom_filename="Episode",
            allow_playlist=True,
        )
        playlist_ydl = build_ydl_options(playlist_opts)
        self.assertEqual(
            playlist_ydl["outtmpl"],
            "/tmp/videos/Episode - %(playlist_index)s.%(ext)s",
        )

    def test_build_ydl_options_audio_preset(self) -> None:
        opts = DownloadOptions(
            url="https://youtu.be/abc123",
            output_dir=Path("/tmp/music"),
            preset_id="audio_mp3",
            allow_playlist=True,
            embed_metadata=False,
        )
        ydl = build_ydl_options(opts)
        self.assertFalse(ydl["noplaylist"])
        self.assertNotIn("merge_output_format", ydl)
        self.assertEqual(
            ydl["postprocessors"],
            [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ],
        )

    def test_parse_progress_dict(self) -> None:
        progress = parse_progress_dict(
            {
                "status": "downloading",
                "downloaded_bytes": 5 * 1024 * 1024,
                "total_bytes": 10 * 1024 * 1024,
                "speed": 2 * 1024 * 1024,
                "eta": 3,
                "filename": "/tmp/video.mp4",
            }
        )
        self.assertEqual(progress.status, "downloading")
        self.assertAlmostEqual(progress.percent, 0.5)
        self.assertIn("50.0%", progress.message)
        self.assertIn("2.0 MB/s", progress.message)
        self.assertIn("ETA 0:03", progress.message)

        finished = parse_progress_dict({"status": "finished", "filename": "/tmp/video.mp4"})
        self.assertEqual(finished.status, "processing")
        self.assertEqual(finished.percent, 1.0)

    def test_download_media_cancellation_before_start(self) -> None:
        cancel = threading.Event()
        cancel.set()
        opts = DownloadOptions(
            url="https://www.youtube.com/watch?v=test",
            output_dir=Path("/tmp/open-video-downloader-test"),
        )
        result = download_media(opts, cancel_event=cancel)
        self.assertFalse(result.success)
        self.assertTrue(result.cancelled)

    def test_download_media_mocked_success(self) -> None:
        progress_events = []

        class FakeYDL:
            def __init__(self, ydl_opts: dict) -> None:
                self.ydl_opts = ydl_opts

            def __enter__(self) -> "FakeYDL":
                return self

            def __exit__(self, *_args) -> None:
                return None

            def extract_info(self, url: str, download: bool = True) -> dict:
                for hook in self.ydl_opts.get("progress_hooks", []):
                    hook(
                        {
                            "status": "downloading",
                            "downloaded_bytes": 50,
                            "total_bytes": 100,
                            "filename": "/tmp/open-video-downloader-test/Sample [123].mp4",
                        }
                    )
                    hook(
                        {
                            "status": "finished",
                            "filename": "/tmp/open-video-downloader-test/Sample [123].mp4",
                        }
                    )
                return {"title": "Sample Video", "id": "123", "ext": "mp4"}

            def prepare_filename(self, _info: dict) -> str:
                return "/tmp/open-video-downloader-test/Sample [123].mp4"

        opts = DownloadOptions(
            url="https://www.youtube.com/watch?v=123",
            output_dir=Path("/tmp/open-video-downloader-test"),
        )
        with patch("open_video_downloader.downloader.yt_dlp.YoutubeDL", FakeYDL):
            result = download_media(opts, on_progress=progress_events.append)

        self.assertTrue(result.success)
        self.assertEqual(result.title, "Sample Video")
        self.assertEqual(result.filepath, Path("/tmp/open-video-downloader-test/Sample [123].mp4"))
        self.assertGreaterEqual(len(progress_events), 3)

    def test_download_media_prefers_final_merged_requested_filepath(self) -> None:
        class MergedYDL:
            def __init__(self, ydl_opts: dict) -> None:
                self.ydl_opts = ydl_opts

            def __enter__(self) -> "MergedYDL":
                return self

            def __exit__(self, *_args) -> None:
                return None

            def extract_info(self, url: str, download: bool = True) -> dict:
                for hook in self.ydl_opts.get("progress_hooks", []):
                    hook(
                        {
                            "status": "finished",
                            "filename": "/tmp/open-video-downloader-test/Sample [123].f140.m4a",
                        }
                    )
                return {
                    "title": "Merged Video",
                    "requested_downloads": [
                        {"filepath": "/tmp/open-video-downloader-test/Sample [123].mp4"}
                    ],
                }

        opts = DownloadOptions(
            url="https://www.youtube.com/watch?v=123",
            output_dir=Path("/tmp/open-video-downloader-test"),
        )
        with patch("open_video_downloader.downloader.yt_dlp.YoutubeDL", MergedYDL):
            result = download_media(opts)

        self.assertTrue(result.success)
        self.assertEqual(
            result.filepath,
            Path("/tmp/open-video-downloader-test/Sample [123].mp4"),
        )


class QueueTests(unittest.TestCase):
    def test_parse_url_list_deduplicates_and_separates_invalid(self) -> None:
        raw = """
        https://youtube.com/watch?v=1
        https://instagram.com/reel/2, https://youtube.com/watch?v=1
        not-a-link   http://vimeo.com/3
        """
        valid, invalid = parse_url_list(raw)
        self.assertEqual(
            valid,
            [
                "https://youtube.com/watch?v=1",
                "https://instagram.com/reel/2",
                "http://vimeo.com/3",
            ],
        )
        self.assertEqual(invalid, ["not-a-link"])

    def test_queue_runs_sequentially_and_supports_retry_and_clear(self) -> None:
        attempts: dict[str, int] = {}
        done_event = threading.Event()

        def fake_download(
            opts: DownloadOptions,
            *,
            on_progress=None,
            cancel_event=None,
        ) -> DownloadResult:
            attempts[opts.url] = attempts.get(opts.url, 0) + 1
            if on_progress:
                on_progress(DownloadProgress(status="downloading", percent=0.5, message="50.0%"))
            if "fail" in opts.url and attempts[opts.url] == 1:
                return DownloadResult(success=False, error="Simulated error")
            return DownloadResult(
                success=True,
                title=f"Title for {opts.url}",
                filepath=opts.output_dir / "file.mp4",
            )

        manager = DownloadQueueManager(download_fn=fake_download)
        manager.enqueue(
            [
                DownloadOptions(url="https://example.com/ok", output_dir=Path("/tmp/q")),
                DownloadOptions(url="https://example.com/fail", output_dir=Path("/tmp/q")),
            ]
        )

        def on_state(running: bool) -> None:
            if not running:
                done_event.set()

        self.assertTrue(manager.start(on_queue_state=on_state))
        self.assertTrue(done_event.wait(timeout=5))

        items = manager.items()
        self.assertEqual(items[0].status, "completed")
        self.assertEqual(items[1].status, "failed")

        # Retry failed item and run again
        self.assertEqual(manager.retry_failed(), 1)
        done_event.clear()
        self.assertTrue(manager.start(on_queue_state=on_state))
        self.assertTrue(done_event.wait(timeout=5))

        items = manager.items()
        self.assertEqual([it.status for it in items], ["completed", "completed"])
        self.assertEqual(manager.clear_finished(), 2)
        self.assertEqual(manager.items(), [])

    def test_queue_cancel_current_vs_stop_all(self) -> None:
        started_first = threading.Event()
        done_event = threading.Event()

        def fake_download(
            opts: DownloadOptions,
            *,
            on_progress=None,
            cancel_event=None,
        ) -> DownloadResult:
            if opts.url.endswith("/1"):
                started_first.set()
                assert cancel_event is not None
                cancel_event.wait(timeout=5)
                return DownloadResult(success=False, cancelled=True, error="Cancelled")
            return DownloadResult(success=True, title="Second", filepath=opts.output_dir / "2.mp4")

        manager = DownloadQueueManager(download_fn=fake_download)
        manager.enqueue(
            [
                DownloadOptions(url="https://example.com/1", output_dir=Path("/tmp/q")),
                DownloadOptions(url="https://example.com/2", output_dir=Path("/tmp/q")),
            ]
        )

        def on_state(running: bool) -> None:
            if not running:
                done_event.set()

        self.assertTrue(manager.start(on_queue_state=on_state))
        self.assertTrue(started_first.wait(timeout=5))
        manager.cancel_current()
        self.assertTrue(done_event.wait(timeout=5))

        items = manager.items()
        self.assertEqual(items[0].status, "cancelled")
        self.assertEqual(items[1].status, "completed")


class EasterEggTests(unittest.TestCase):
    def test_click_counter_triggers_every_fifth_click(self) -> None:
        from open_video_downloader.fireworks import ClickEasterEggCounter

        counter = ClickEasterEggCounter(threshold=5)
        for _ in range(4):
            self.assertIsNone(counter.record_click())
        first_msg = counter.record_click()
        self.assertEqual(first_msg, "All Glory to the Hypnotoad")

        for _ in range(4):
            self.assertIsNone(counter.record_click())
        second_msg = counter.record_click()
        self.assertEqual(second_msg, "All Glory to the Hypnotoad")

    def test_firework_particles_spawn_and_expire(self) -> None:
        import random
        from open_video_downloader.fireworks import spawn_burst_particles

        particles = spawn_burst_particles(100.0, 80.0, count=20, rng=random.Random(42))
        self.assertEqual(len(particles), 20)
        self.assertTrue(all(p.step(0.016) for p in particles))
        for _ in range(200):
            particles = [p for p in particles if p.step(0.016)]
        self.assertEqual(particles, [])


if __name__ == "__main__":
    unittest.main()
