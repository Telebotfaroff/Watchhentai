import asyncio
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import requests


class DownloadError(RuntimeError):
    pass


class ProcessCancelled(RuntimeError):
    pass


def _safe_filename(title: str) -> str:
    name = re.sub(r"[\\\\/:*?\"<>|]+", "_", title).strip(" ._")
    return (name[:150] or "watchhentai-video") + ".mp4"


def _download(url: str, output_dir: str, referer: str = "", title: str = "watchhentai-video",
              progress_callback=None) -> tuple[str, dict]:
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    job_dir = Path(output_dir) / uuid.uuid4().hex
    job_dir.mkdir(parents=True, exist_ok=True)
    target = job_dir / _safe_filename(title)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "video/mp4,video/*,application/octet-stream;q=0.9,*/*;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
        headers["Origin"] = f"{urlparse(referer).scheme}://{urlparse(referer).netloc}"

    last_error = None
    for attempt in range(3):
        try:
            with requests.Session() as session:
                with session.get(url, headers=headers, stream=True, allow_redirects=True, timeout=(20, 90)) as response:
                    response.raise_for_status()
                    content_type = (response.headers.get("Content-Type") or "").lower()
                    if "text/html" in content_type:
                        raise DownloadError("The Download URL returned an HTML page instead of a video.")
                    expected_size = int(response.headers.get("Content-Length") or 0)
                    downloaded = 0
                    if progress_callback:
                        progress_callback(0, expected_size)
                    with target.open("wb") as output:
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            if not chunk:
                                continue
                            output.write(chunk)
                            downloaded += len(chunk)
                            if progress_callback:
                                progress_callback(downloaded, expected_size)
                    if downloaded == 0:
                        raise DownloadError("The server returned an empty video file.")
                    if expected_size and downloaded != expected_size:
                        raise DownloadError(
                            f"Incomplete download: received {downloaded} of {expected_size} bytes."
                        )
                    return str(target), {
                        "url": url, "final_url": response.url,
                        "content_type": content_type, "size": downloaded,
                    }
        except ProcessCancelled:
            target.unlink(missing_ok=True)
            try:
                job_dir.rmdir()
            except OSError:
                pass
            raise
        except DownloadError:
            target.unlink(missing_ok=True)
            try:
                job_dir.rmdir()
            except OSError:
                pass
            raise
        except (requests.RequestException, OSError) as exc:
            last_error = exc
            target.unlink(missing_ok=True)
            if attempt < 2:
                time.sleep(attempt + 1)

    try:
        job_dir.rmdir()
    except OSError:
        pass
    raise DownloadError(f"Direct HTTP download failed: {last_error}") from last_error


async def download_video(
    url: str, output_dir: str, referer: str = "", title: str = "watchhentai-video",
    progress_callback=None,
) -> tuple[str, dict]:
    return await asyncio.to_thread(
        _download, url, output_dir, referer, title, progress_callback
    )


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
