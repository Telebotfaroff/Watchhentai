import asyncio
import html
import logging
import os

from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from downloader import DownloadError, cleanup_download, download_video, file_size_mb
from scraper import extract_download_url, scrape_page_metadata, scrape_series_details, scrape_series_page
from uploader import create_uploader, upload_video
from url_parser import is_series_index, parse_watchhentai_url

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
log = logging.getLogger("watchhentai")


async def post_init(application: Application):
    client = create_uploader()
    await client.start()
    application.bot_data["wzgram"] = client
    log.info("WZGram MTProto uploader connected and ready")


async def post_shutdown(application: Application):
    client = application.bot_data.get("wzgram")
    if client:
        try:
            await client.stop()
        except Exception:
            log.exception("Error while stopping WZGram client")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Send a WatchHentai series or episode URL to process it.\\n\\n"
        "Commands:\\n/series [page] — browse the series index\\n/start — show this help"
    )


async def show_series_index(update: Update, page: int = 1):
    status = await update.message.reply_text(f"Reading series page {page}…")
    try:
        data = await asyncio.to_thread(scrape_series_page, page)
        if not data["series"]:
            await status.edit_text("No series links were found on that page.")
            return
        lines = [f"<b>Series — page {page}" +
                 (f" of {data['total_pages']}" if data["total_pages"] else "") + "</b>"]
        for item in data["series"][:35]:
            lines.append(f'• <a href="{html.escape(item["url"], quote=True)}">{html.escape(item["title"])}</a>')
        lines.append(f"\\nNext: <code>/series {page + 1}</code>")
        await status.edit_text("\\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)
    except Exception as exc:
        log.exception("Series index scrape failed")
        await status.edit_text(f"Could not read the series page: {str(exc)[:300]}")


async def series_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    page = 1
    if context.args:
        try:
            page = int(context.args[0])
        except ValueError:
            await update.message.reply_text("Usage: /series [page number]")
            return
    await show_series_index(update, page)


async def show_series_details(update: Update, url: str):
    status = await update.message.reply_text("Reading series and episode list…")
    try:
        data = await asyncio.to_thread(scrape_series_details, url)
        lines = [f"<b>{html.escape(data['title'])}</b>", ""]
        if not data["episodes"]:
            lines.append("No episode links were detected on this series page.")
        else:
            for episode in data["episodes"][:40]:
                lines.append(f'• <a href="{html.escape(episode["url"], quote=True)}">{html.escape(episode["title"])}</a>')
        lines.append("\\nSend an episode URL to download it.")
        await status.edit_text("\\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)
    except Exception as exc:
        log.exception("Series details scrape failed")
        await status.edit_text(f"Could not read this series: {str(exc)[:300]}")


async def handle_url(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        url = parse_watchhentai_url((update.message.text or "").strip())
    except ValueError:
        await update.message.reply_text("Please send a valid WatchHentai URL.")
        return

    if is_series_index(url):
        await show_series_index(update)
        return
    if urlparse_path(url).startswith("/series/"):
        await show_series_details(update, url)
        return

    status = await update.message.reply_text("Reading episode metadata…")
    downloaded_path = None
    try:
        metadata = await asyncio.to_thread(scrape_page_metadata, url)
        title = metadata["title"]
        await status.edit_text(f"Found: {title}\\nResolving the website Download button…")
        download_url = await asyncio.to_thread(extract_download_url, url)
        await status.edit_text(f"Download link found. Downloading {title}…")
        await context.bot.send_chat_action(update.effective_chat.id, ChatAction.UPLOAD_VIDEO)
        downloaded_path, info = await download_video(
            download_url,
            os.getenv("DOWNLOAD_DIR", "downloads"),
            referer=url,
            title=title,
        )
        size = file_size_mb(downloaded_path)
        max_size = float(os.getenv("MAX_FILE_SIZE_MB", "1900"))
        if size > max_size:
            raise DownloadError(f"Downloaded file is {size:.1f} MB; configured limit is {max_size:.0f} MB.")
        await status.edit_text(f"Downloaded {title}. Uploading ({size:.1f} MB) through WZGram MTProto…")
        await upload_video(
            context.application.bot_data["wzgram"],
            update.effective_chat.id,
            downloaded_path,
            title,
            url,
        )
        cleanup_download(downloaded_path)
        await status.edit_text(f"Uploaded successfully through WZGram: {title}")
    except Exception as exc:
        log.exception("Episode processing failed")
        await status.edit_text(
            f"Could not complete this episode.\\n{str(exc)[:700]}" +
            ("\\nThe temporary file was kept for troubleshooting." if downloaded_path else "")
        )


def urlparse_path(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).path


def main():
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token or token == "YOUR_TELEGRAM_BOT_TOKEN":
        raise RuntimeError("Set BOT_TOKEN in your environment.")
    app = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("series", series_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url))
    log.info("WatchHentai bot starting")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
