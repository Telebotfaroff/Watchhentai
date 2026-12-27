import asyncio
import html
import logging
import os

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    MessageHandler, filters,
)

from downloader import DownloadError, cleanup_download, download_video, file_size_mb
from scraper import extract_download_url, scrape_page_metadata, scrape_series_details, scrape_series_page
from uploader import create_uploader, upload_video
from url_parser import is_series_index, parse_watchhentai_url

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
log = logging.getLogger("watchhentai")

MAX_SERIES_EPISODES = 40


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
        "Send a WatchHentai series or episode URL to process it.\n\n"
        "Commands:\n/series [page] — browse the series index\n/start — show this help"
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
        lines.append(f"\nNext: <code>/series {page + 1}</code>")
        await status.edit_text("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)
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


async def show_series_details(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str):
    status = await update.message.reply_text("Reading series and episode list…")
    try:
        data = await asyncio.to_thread(scrape_series_details, url)
        episodes = data["episodes"]
        if not episodes:
            await status.edit_text(
                f"<b>{html.escape(data['title'])}</b>\n\nNo episode links were detected.",
                parse_mode="HTML",
            )
            return

        selected = episodes[:MAX_SERIES_EPISODES]
        context.user_data["pending_series"] = {
            "title": data["title"],
            "url": data["url"],
            "episodes": selected,
        }
        lines = [
            f"<b>{html.escape(data['title'])}</b>",
            f"Found <b>{len(episodes)}</b> episode(s).",
        ]
        if len(episodes) > MAX_SERIES_EPISODES:
            lines.append(f"Only the first {MAX_SERIES_EPISODES} episodes can be queued in one batch.")
        lines.extend(["", "Episodes:"])
        for index, episode in enumerate(selected, 1):
            lines.append(
                f'{index}. <a href="{html.escape(episode["url"], quote=True)}">'
                f'{html.escape(episode["title"])}</a>'
            )
        lines.extend(["", "Choose Download All to process them one at a time."])
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(f"Download All ({len(selected)})", callback_data="series:all"),
            InlineKeyboardButton("Cancel", callback_data="series:cancel"),
        ]])
        await status.edit_text(
            "\n".join(lines), parse_mode="HTML",
            disable_web_page_preview=True, reply_markup=keyboard,
        )
    except Exception as exc:
        log.exception("Series details scrape failed")
        await status.edit_text(f"Could not read this series: {str(exc)[:300]}")


async def process_episode(client, chat_id: int, episode: dict, status, index=None, total=None):
    downloaded_path = None
    title = episode.get("title") or "WatchHentai episode"
    url = episode["url"]
    prefix = f"[{index}/{total}] " if index is not None else ""
    try:
        await status.edit_text(f"{prefix}Reading episode metadata…\n{html.escape(title)}")
        metadata = await asyncio.to_thread(scrape_page_metadata, url)
        title = metadata["title"] or title
        await status.edit_text(f"{prefix}Resolving Download button…\n{html.escape(title)}")
        download_url = await asyncio.to_thread(extract_download_url, url)
        await status.edit_text(f"{prefix}Downloading…\n{html.escape(title)}")
        await status.get_bot().send_chat_action(chat_id, ChatAction.UPLOAD_VIDEO)
        downloaded_path, _info = await download_video(
            download_url,
            os.getenv("DOWNLOAD_DIR", "downloads"),
            referer=url,
            title=title,
        )
        size = file_size_mb(downloaded_path)
        max_size = float(os.getenv("MAX_FILE_SIZE_MB", "1900"))
        if size > max_size:
            raise DownloadError(
                f"Downloaded file is {size:.1f} MB; configured limit is {max_size:.0f} MB."
            )
        await status.edit_text(
            f"{prefix}Downloaded ({size:.1f} MB). Uploading through WZGram…\n"
            f"{html.escape(title)}"
        )
        await upload_video(client, chat_id, downloaded_path, title, url)
        cleanup_download(downloaded_path)
        return True, title, None
    except Exception as exc:
        log.exception("Episode processing failed: %s", url)
        return False, title, str(exc)[:350]


async def series_download_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    pending = context.user_data.get("pending_series")
    if query.data == "series:cancel":
        context.user_data.pop("pending_series", None)
        await query.edit_message_text("Series download cancelled.")
        return
    if not pending:
        await query.edit_message_text("This series selection has expired. Send the series URL again.")
        return
    if context.user_data.get("series_running"):
        await query.answer("A series batch is already running.", show_alert=True)
        return

    context.user_data["series_running"] = True
    context.user_data.pop("pending_series", None)
    episodes = pending["episodes"]
    chat_id = update.effective_chat.id
    successes = []
    failures = []
    client = context.application.bot_data["wzgram"]
    try:
        await query.edit_message_text(
            f"Starting <b>{html.escape(pending['title'])}</b>\n"
            f"Queued: {len(episodes)} episode(s). Processing one at a time.",
            parse_mode="HTML",
        )
        for index, episode in enumerate(episodes, 1):
            ok, title, error = await process_episode(
                client, chat_id, episode, query.message, index=index, total=len(episodes)
            )
            if ok:
                successes.append(title)
            else:
                failures.append((title, error))

        lines = [
            f"<b>Series batch finished: {html.escape(pending['title'])}</b>",
            f"Successful: <b>{len(successes)}</b> / {len(episodes)}",
            f"Failed: <b>{len(failures)}</b> / {len(episodes)}",
        ]
        if successes:
            lines.extend(["", "<b>Uploaded</b>"])
            lines.extend(f"• {html.escape(title)}" for title in successes[:20])
        if failures:
            lines.extend(["", "<b>Failed</b>"])
            lines.extend(
                f"• {html.escape(title)} — {html.escape(error)}"
                for title, error in failures[:20]
            )
        await query.message.edit_text("\n".join(lines), parse_mode="HTML")
    except Exception:
        log.exception("Series batch failed unexpectedly")
        await query.message.edit_text(
            f"Series batch stopped unexpectedly. Completed {len(successes) + len(failures)} "
            f"of {len(episodes)} episodes. Check the bot log for details."
        )
    finally:
        context.user_data["series_running"] = False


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
        await show_series_details(update, context, url)
        return

    status = await update.message.reply_text("Preparing episode…")
    client = context.application.bot_data["wzgram"]
    ok, title, error = await process_episode(client, update.effective_chat.id, {"url": url}, status)
    if ok:
        await status.edit_text(f"Uploaded successfully through WZGram: {html.escape(title)}")
    else:
        await status.edit_text(
            f"Could not complete this episode.\n{html.escape(error or 'Unknown error')}"
            "\nThe temporary file, if any, was kept for troubleshooting."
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
    app.add_handler(CallbackQueryHandler(series_download_callback, pattern=r"^series:(all|cancel)$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url))
    log.info("WatchHentai bot starting")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
