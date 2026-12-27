import asyncio
import logging
import os

from wzgram import Client

log = logging.getLogger("watchhentai.uploader")
_upload_lock = asyncio.Lock()


def create_uploader() -> Client:
    required = ("API_ID", "API_HASH", "BOT_TOKEN")
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        raise RuntimeError("Missing WZGram credentials: " + ", ".join(missing))

    return Client(
        os.getenv("WZGRAM_SESSION_NAME", "watchhentai_wzgram"),
        api_id=int(os.environ["API_ID"]),
        api_hash=os.environ["API_HASH"],
        bot_token=os.environ["BOT_TOKEN"],
        no_updates=True,
    )


async def upload_video(
    client: Client,
    chat_id: int,
    video_path: str,
    title: str,
    source_url: str,
):
    size = os.path.getsize(video_path)
    max_bytes = int(float(os.getenv("MAX_FILE_SIZE_MB", "1900")) * 1_000_000)
    if size > max_bytes:
        raise ValueError(
            f"File is {size / 1_000_000:.1f} MB; configured upload limit is "
            f"{max_bytes / 1_000_000:.0f} MB."
        )

    caption = f'<b>{title}</b>' + chr(10) * 2 + f'<a href="{source_url}">Source page</a>'
    log.info("Uploading %s (%.1f MB) through WZGram MTProto", title, size / 1_000_000)
    async with _upload_lock:
        return await client.send_video(
            chat_id=chat_id,
            video=video_path,
            caption=caption[:1024],
            parse_mode="html",
            supports_streaming=True,
        )
