import asyncio
import html
import logging
import os
from urllib.parse import unquote, urlparse

from wzgram import Client

from media_metadata import create_video_metadata

log = logging.getLogger("watchhentai.uploader")
_upload_lock = asyncio.Lock()


def create_uploader() -> Client:
    required = ("API_ID", "API_HASH", "BOT_TOKEN")
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        raise RuntimeError("Missing WZGram credentials: " + ", ".join(missing))

    proxy = None
    proxy_url = os.getenv("WZGRAM_PROXY", "").strip()
    if proxy_url:
        parsed = urlparse(proxy_url)
        scheme = parsed.scheme.lower()
        if scheme == "socks5h":
            scheme = "socks5"
        if scheme not in {"socks4", "socks5", "http"} or not parsed.hostname or not parsed.port:
            raise RuntimeError("WZGRAM_PROXY must be a valid socks4://, socks5://, or http:// URL.")
        proxy = {
            "scheme": scheme,
            "hostname": parsed.hostname,
            "port": parsed.port,
        }
        if parsed.username:
            proxy["username"] = unquote(parsed.username)
        if parsed.password:
            proxy["password"] = unquote(parsed.password)

    return Client(
        os.getenv("WZGRAM_SESSION_NAME", "watchhentai_wzgram"),
        api_id=int(os.environ["API_ID"]),
        api_hash=os.environ["API_HASH"],
        bot_token=os.environ["BOT_TOKEN"],
        proxy=proxy,
        no_updates=True,
    )


async def upload_video(
    client: Client,
    chat_id: int,
    video_path: str,
    title: str,
    source_url: str,
    progress=None,
):
    size = os.path.getsize(video_path)
    max_bytes = int(float(os.getenv("MAX_FILE_SIZE_MB", "1900")) * 1_000_000)
    if size > max_bytes:
        raise ValueError(
            f"File is {size / 1_000_000:.1f} MB; configured upload limit is "
            f"{max_bytes / 1_000_000:.0f} MB."
        )

    media, thumbnail_path = await asyncio.to_thread(create_video_metadata, video_path)
    caption = (
        f'<b>{html.escape(title)}</b>' + chr(10) * 2
        + f'<a href="{html.escape(source_url, quote=True)}">Source page</a>'
    )
    log.info(
        "Uploading %s (%.1f MB; %ss, %sx%s) through WZGram MTProto",
        title, size / 1_000_000, media["duration"], media["width"], media["height"],
    )
    try:
        async with _upload_lock:
            return await client.send_video(
                chat_id=chat_id,
                video=video_path,
                caption=caption[:1024],
                parse_mode="html",
                duration=media["duration"],
                width=media["width"],
                height=media["height"],
                thumb=thumbnail_path,
                file_name=os.path.basename(video_path),
                supports_streaming=True,
                progress=progress,
            )
    finally:
        try:
            os.unlink(thumbnail_path)
        except FileNotFoundError:
            pass
