import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from downloader import DownloadError, cleanup_download, download_video, file_size_mb
from scraper import scrape_page_metadata, scrape_series_page
from uploader import upload_video
from url_parser import is_series_index, parse_watchhentai_url

load_dotenv()
logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("watchhentai")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Send a WatchHentai series or episode URL to process it.\n\n"
        "Commands:\n/series [page] — browse the series index\n"
        "/start — show this help"
    )


async def series_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    page = 1
    if context.args:
        try:
            page = int(context.args[0])
        except ValueError:
            await update.message.reply_text("Usage: /series [page number]")
            return

    status = await update.message.reply_text(f"Reading series page {page}…")
    try:
        data = await __import__("asyncio").to_thread(scrape_series_page, page)
        items = data["series"]
        if not items:
            await status.edit_text("No series links were found on that page.")
            return

        lines = [f"<b>Series — page {page}"
                 + (f" of {data['total_pages']}" if data["total_pages"] else "")
                 + "</b>"]
        for item in items[:35]:
            title = item["title"].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            url = item["url"].replace("&", "&amp;")
            lines.append(f'• <a href="{url}">{title}</a>')
        lines.append(f"\nNext: <code>/series {page + 1}</code>")
        await status.edit_text("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)
    except Exception as exc:
        log.exception("Series scrape failed")
        await status.edit_text(f"Could not read the series page: {str(exc)[:300]}")


async def handle_url(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = (update.message.text or "").strip()
    try:
        url = parse_watchhentai_url(raw)
    except ValueError:
        await update.message.reply_text("Please send a valid WatchHentai URL.")
        return

    if is_series_index(url):
        await series_command(update, context)
        return

    status = await update.message.reply_text("Reading page metadata…")
    downloaded_path = None
    try:
        metadata = await __import__("asyncio").to_thread(scrape_page_metadata, url)
        title = metadata["title"]
        await status.edit_text(f"Found: {title}\nTrying to download…")
        await context.bot.send_chat_action(update.effective_chat.id, ChatAction.UPLOAD_VIDEO)

        download_dir = os.getenv("DOWNLOAD_DIR", "downloads")
        downloaded_path, info = await download_video(url, download_dir)
        size = file_size_mb(downloaded_path)
        max_size = float(os.getenv("MAX_FILE_SIZE_MB", "1950"))
        if size > max_size:
            raise DownloadError(f"Downloaded file is {size:.1f} MB; configured limit is {max_size:.0f} MB.")

        await status.edit_text(f"Downloaded {title}. Uploading ({size:.1f} MB)…")
        await upload_video(context.bot, update.effective_chat.id, downloaded_path, title, url)
        cleanup_download(downloaded_path)
        await status.edit_text(f"Uploaded successfully: {title}")
    except Exception as exc:
        log.exception("URL processing failed")
        await status.edit_text(
            f"Could not complete this URL.\n{str(exc)[:700]}"
            + ("\nThe temporary file was kept for troubleshooting." if downloaded_path else "")
        )


def main():
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token or token == "YOUR_TELEGRAM_BOT_TOKEN":
        raise RuntimeError("Set BOT_TOKEN in your .env file.")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("series", series_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url))
    log.info("WatchHentai bot starting")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
