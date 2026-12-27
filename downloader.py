import asyncio
import os
from pathlib import Path
import uuid

from yt_dlp import YoutubeDL


class DownloadError(RuntimeError):
    pass


def _download(url: str, output_dir: str) -> tuple[str, dict]:
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    job_dir = Path(output_dir) / uuid.uuid4().hex
    job_dir.mkdir(parents=True, exist_ok=True)

    options = {
        "outtmpl": str(job_dir / "%(title).160B-%(id)s.%(ext)s"),
        "format": "best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "retries": 3,
        "fragment_retries": 3,
        "quiet": True,
        "no_warnings": True,
    }

    try:
        with YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
            filename = ydl.prepare_filename(info)
            final_path = Path(filename)
            if not final_path.exists():
                candidates = list(job_dir.glob("*"))
                if not candidates:
                    raise DownloadError("yt-dlp finished but no media file was created.")
                final_path = candidates[0]
            return str(final_path), info
    except Exception as exc:
        raise DownloadError(f"Could not download this page: {exc}") from exc


async def download_video(url: str, output_dir: str) -> tuple[str, dict]:
    return await asyncio.to_thread(_download, url, output_dir)


def cleanup_download(path: str) -> None:
    file_path = Path(path)
    try:
        if file_path.exists():
            file_path.unlink()
        parent = file_path.parent
        if parent.exists() and parent.is_dir():
            parent.rmdir()
    except OSError:
        pass


def file_size_mb(path: str) -> float:
    return os.path.getsize(path) / (1024 * 1024)
