"""Extract Telegram video attributes and create a JPEG thumbnail."""

import os
import re
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg


def create_video_metadata(video_path: str) -> tuple[dict, str]:
    """Return duration/dimensions and a temporary JPEG thumbnail path."""
    video = Path(video_path)
    if not video.is_file() or video.stat().st_size == 0:
        raise ValueError("Cannot read video file for metadata extraction.")

    fd, thumb_path = tempfile.mkstemp(prefix="watchhentai-thumb-", suffix=".jpg", dir=str(video.parent))
    os.close(fd)
    os.unlink(thumb_path)

    command = [
        imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "info",
        "-ss", "1", "-i", str(video), "-map", "0:v:0", "-frames:v", "1",
        "-vf", "scale='min(480,iw)':-2", "-q:v", "3", "-y", thumb_path,
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=90)
        diagnostics = result.stderr or ""
        duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", diagnostics)
        video_line = next((line for line in diagnostics.splitlines() if "Video:" in line), "")
        dimensions_match = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", video_line)
        if result.returncode != 0 or not os.path.isfile(thumb_path) or os.path.getsize(thumb_path) == 0:
            # Very short clips may not have a frame at the one-second seek point.
            fallback = command.copy()
            fallback[fallback.index("-ss") + 1] = "0"
            result = subprocess.run(fallback, capture_output=True, text=True, timeout=90)
            diagnostics = result.stderr or diagnostics
            duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", diagnostics)
            video_line = next((line for line in diagnostics.splitlines() if "Video:" in line), video_line)
            dimensions_match = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", video_line)

        if result.returncode != 0 or not os.path.isfile(thumb_path) or os.path.getsize(thumb_path) == 0:
            raise RuntimeError("FFmpeg could not generate a video thumbnail.")
        if not dimensions_match:
            raise RuntimeError("Could not read video dimensions from the media file.")
        if not duration_match:
            raise RuntimeError("Could not read video duration from the media file.")

        hours, minutes, seconds = duration_match.groups()
        duration = round(int(hours) * 3600 + int(minutes) * 60 + float(seconds))
        width, height = map(int, dimensions_match.groups())
        if duration < 1 or width < 1 or height < 1:
            raise RuntimeError("The video metadata is invalid.")
        return {"duration": duration, "width": width, "height": height}, thumb_path
    except Exception:
        if os.path.exists(thumb_path):
            os.unlink(thumb_path)
        raise
