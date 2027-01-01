# SPDX-License-Identifier: GPL-3.0-or-later
"""Read durations and small stills outside the GTK thread."""

import logging
import os
import stat
import subprocess
import weakref
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from gi.repository import Gdk, GdkPixbuf, Gio, GLib

logger = logging.getLogger("bioscope")
SECOND = 1_000_000_000
_WORKERS = ThreadPoolExecutor(2, thread_name_prefix="covers")
_CACHE_LIMIT = 500

# A protocol restriction alone still lets playlist demuxers open other files.
_INPUT_OPTIONS = (
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    (
        "mov,matroska,avi,asf,flv,live_flv,mpeg,mpegts,mpegtsraw,mpegvideo,m4v,"
        "ogg,rm,mxf,asf_o,flac,wav,aac,mp3,ac3,eac3,dts,ape,wv,amr,aiff,"
        "h264,hevc,vvc,av1,ivf,vp8,vp9,vc1,dv,gxf,nut,wtv,yuv4mpegpipe,"
        "gif,apng,webp_pipe,mjpeg,mj2,smk,bink,roq,flic,swf,film_cpk,3dostr"
    ),
)


def _frame_command(path: str, position: int, width: int) -> list[str]:
    height = width * 9 // 16
    return [
        "ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
        "-skip_frame", "nokey", "-probesize", "1M", "-noaccurate_seek",
        "-ss", f"{position / SECOND:.3f}", *_INPUT_OPTIONS, "-i", f"file:{path}",
        "-map", "0:V:0", "-an", "-sn", "-dn", "-frames:v", "1",
        "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
        "-f", "image2pipe", "-c:v", "mjpeg", "-threads", "1", "-q:v", "4", "-",
    ]  # fmt: skip


def cached_thumbnail(gfile: Gio.File, width: int) -> Gdk.Texture | None:
    """Load a valid desktop thumbnail at display size on a worker."""
    keys = [
        ("thumbnail::path" + suffix, "thumbnail::is-valid" + suffix)
        for suffix in ("-large", "-xlarge", "")
    ]
    try:
        info = gfile.query_info(
            ",".join(key for pair in keys for key in pair), Gio.FileQueryInfoFlags.NONE
        )
    except GLib.Error:
        return None
    for path_key, valid_key in keys:
        try:
            if info.get_attribute_boolean(valid_key) and (
                path := info.get_attribute_byte_string(path_key)
            ):
                image = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, width, -1, True)
                if image is not None:
                    return Gdk.Texture.new_for_pixbuf(image)
        except GLib.Error:
            continue
    return None


def _save(file: Path, data: bytes) -> None:
    try:
        file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=file.parent, delete_on_close=False) as tmp:
            tmp.write(data)
            tmp.close()
            os.replace(tmp.name, file)
        files = list(file.parent.glob("*.jpg"))
        if len(files) > _CACHE_LIMIT:
            files.sort(key=lambda f: f.stat().st_mtime_ns)
            for old in files[:-_CACHE_LIMIT]:
                old.unlink(missing_ok=True)
    except OSError:
        logger.warning("Cannot cache thumbnail %s", file, exc_info=True)


class _Job:
    """Only this object crosses threads. Widget callbacks stay with the probe."""

    def __init__(self, generation: int) -> None:
        self.generation = generation
        self.process: subprocess.Popen[bytes] | None = None
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True
        if process := self.process:
            process.kill()

    def run(self, command: list[str]) -> bytes:
        if self.cancelled:
            return b""
        tool = command[0]
        if nice := GLib.find_program_in_path("nice"):
            command = [nice, "-n", "10", *command]
        with subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        ) as process:
            self.process = process
            try:
                if self.cancelled:
                    process.kill()
                output, _ = process.communicate(timeout=6)
                if process.returncode and not self.cancelled:
                    logger.warning("%s exited with status %d", tool, process.returncode)
                    return b""
                return output
            except subprocess.TimeoutExpired:
                logger.warning("%s timed out", tool)
                process.kill()
                return b""
            finally:
                self.process = None

    def read(self, path: str, width: int, position: int) -> int | Gdk.Texture | None:
        if self.cancelled or not os.path.isabs(path):
            return None
        try:
            info = os.stat(path)
        except OSError:
            return None
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            return None
        if not width:
            raw = self.run([
                "ffprobe",
                "-v",
                "error",
                *_INPUT_OPTIONS,
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                f"file:{path}",
            ])
            if not raw:
                return None
            seconds = float(raw)
            return int(seconds * SECOND) if 0 < seconds < 1e10 else None

        key = sha256(os.fsencode(f"{path}:{info.st_mtime_ns}:{info.st_size}:{width}"))
        file = Path(
            GLib.get_user_cache_dir(), "bioscope", "covers", key.hexdigest() + ".jpg"
        )
        try:
            return Gdk.Texture.new_from_filename(str(file))
        except GLib.Error:
            pass
        if texture := cached_thumbnail(Gio.File.new_for_path(path), width):
            return texture
        data = self.run(_frame_command(path, position, width))
        if data and not self.cancelled:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
            _save(file, data)
            return texture
        return None

    def work(
        self,
        owner: weakref.ReferenceType["MediaProbe"],
        key: tuple[str, int],
        position: int,
    ) -> None:
        if self.cancelled:
            return
        try:
            path, width = key
            value = self.read(path, width, position)
        except Exception:
            if not self.cancelled:
                logger.exception("Cannot probe %s", key[0])
            value = None
        if not self.cancelled:
            GLib.idle_add(self.finish, owner, key, value)

    def finish(
        self,
        owner: weakref.ReferenceType["MediaProbe"],
        key: tuple[str, int],
        value: int | Gdk.Texture | None,
    ) -> None:
        probe = owner()
        if self.cancelled or probe is None:
            return
        probe.complete(self, key, value)


class MediaProbe:
    """Two workers shared by all windows. Call stop when the view goes away."""

    def __init__(self) -> None:
        self.durations: dict[str, int | None] = {}
        self.covers: dict[str, Gdk.Texture | None] = {}
        self._jobs: dict[tuple[str, int], tuple[_Job, list[Callable[[], None]]]] = {}
        self._generation = 0

    def request_duration(self, path: str, done: Callable[[], None]) -> None:
        self._add(path, 0, done)

    def request_cover(
        self, path: str, done: Callable[[], None], width: int = 96
    ) -> None:
        self._add(path, width, done)

    def _add(self, path: str, width: int, done: Callable[[], None]) -> None:
        key = path, width
        if key in self._jobs:
            self._jobs[key][1].append(done)
            return
        job = _Job(self._generation)
        self._jobs[key] = job, [done]
        _WORKERS.submit(
            job.work, weakref.ref(self), key, (self.durations.get(path) or 0) // 10
        )

    def complete(
        self, job: _Job, key: tuple[str, int], value: int | Gdk.Texture | None
    ) -> None:
        """Cache the result and notify rows still waiting for this job."""
        path, width = key
        _, callbacks = self._jobs.pop(key)
        if width:
            assert not isinstance(value, int)
            self.covers[path] = value
            if len(self.covers) > 48:
                del self.covers[next(iter(self.covers))]
        else:
            assert value is None or isinstance(value, int)
            self.durations[path] = value
        for callback in callbacks:
            if self._generation != job.generation:
                break
            callback()

    def keep_visible(self, paths: set[str]) -> None:
        """Drop stale requests when rows are recycled during fast scrolling."""
        for key in list(self._jobs):
            if key[0] not in paths:
                job, _ = self._jobs.pop(key)
                job.cancel()

    def stop(self) -> None:
        self._generation += 1
        for job, _ in self._jobs.values():
            job.cancel()
        self._jobs.clear()
        self.covers.clear()
        self.durations.clear()
