# SPDX-License-Identifier: GPL-3.0-or-later
"""Local playback fixture shared by headless and installed tests."""

import subprocess
from pathlib import Path


def make_video(
    video: Path,
    source: str = "testsrc2=size=160x90:rate=24:duration=2",
    *,
    codec: str = "mpeg4",
) -> None:
    metadata = video.with_suffix(".txt")
    metadata.write_text(
        ";FFMETADATA1\ntitle=Sample\n[CHAPTER]\nTIMEBASE=1/1000\n"
        "START=0\nEND=2000\ntitle=First\n"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            source,
            "-i",
            str(metadata),
            "-map_metadata",
            "1",
            "-threads",
            "2",
            "-c:v",
            codec,
            "-movflags",
            "+faststart",
            "-y",
            str(video),
        ],
        check=True,
    )
