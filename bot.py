import asyncio
import html
import logging
import math
import os
import json
import tempfile
import threading
import time
from collections import deque
from urllib.parse import urlparse

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import BadRequest
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    MessageHandler, filters,
)

from downloader import DownloadError, ProcessCancelled, cleanup_download, download_video, file_size_mb
from scraper import extract_download_url, scrape_page_metadata, scrape_series_details, scrape_series_page
from uploader import create_uploader, upload_video
from url_parser import is_series_index, parse_watchhentai_url

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
log = logging.getLogger("watchhentai")

MAX_SERIES_EPISODES = 40
PROGRESS_REFRESH_SECONDS = 10
BAR_WIDTH = 12
UPLOAD_SETTINGS_FILE = os.getenv("UPLOAD_SETTINGS_FILE", "upload_settings.json")


def _load_upload_settings():
    try:
        with open(UPLOAD_SETTINGS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
        chat_id = data.get("upload_chat_id")
        return {"upload_chat_id": int(chat_id) if chat_id is not None else None}
    except FileNotFoundError:
        return {"upload_chat_id": None}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        log.exception("Could not read upload settings; using private-chat uploads")
        return {"upload_chat_id": None}


def _save_upload_settings(chat_id):
    directory = os.path.dirname(os.path.abspath(UPLOAD_SETTINGS_FILE))
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".upload-settings-", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump({"upload_chat_id": chat_id}, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, UPLOAD_SETTINGS_FILE)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _is_owner(update: Update) -> bool:
    owner_id = os.getenv("OWNER_ID", "").strip()
    return bool(
        owner_id and update.effective_user
        and str(update.effective_user.id) == owner_id
        and update.effective_chat and update.effective_chat.type == "private"
    )


def _progress_bar(current: int, total: int) -> str:
    if total <= 0:
        return "░" * BAR_WIDTH
    filled = max(0, min(BAR_WIDTH, int(BAR_WIDTH * current / total)))
    return "█" * filled + "░" * (BAR_WIDTH - filled)


def _format_bytes(value: int) -> str:
    value = max(0, int(value))
    if value >= 1024 ** 3:
        return f"{value / (1024 ** 3):.2f} GB"
    return f"{value / (1024 ** 2):.1f} MB"


def _format_duration(seconds: float) -> str:
    if seconds < 0 or not math.isfinite(seconds):
        return "Calculating…"
    seconds = int(seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class ProgressReporter:
    def __init__(self, message, title: str, batch_label: str = "", requester_id=None):
        self.message = message
        self.requester_id = requester_id
        self.cancel_event = threading.Event()
        self.title = title
        self.batch_label = batch_label
        self.phase = "Preparing"
        self.current = 0
        self.total = 0
        self.started = time.monotonic()
        self.updated = self.started
        self.samples = deque(maxlen=20)
        self.speed_bps = 0.0
        self.lock = asyncio.Lock()
        self.refresh_task = None
        self.closed = False

    def set(self, phase: str, current: int = 0, total: int = 0):
        now = time.monotonic()
        current = max(0, int(current or 0))
        if phase != self.phase or current < self.current:
            self.samples.clear()
            self.speed_bps = 0.0
        self.phase = phase
        self.current = current
        self.total = max(0, int(total or 0))
        self.updated = now
        if phase in {"Downloading", "Uploading to Telegram"}:
            self.samples.append((now, current))
            while len(self.samples) > 1 and now - self.samples[0][0] > 15:
                self.samples.popleft()
            if len(self.samples) >= 2:
                elapsed = self.samples[-1][0] - self.samples[0][0]
                transferred = self.samples[-1][1] - self.samples[0][1]
                if elapsed > 0 and transferred >= 0:
                    self.speed_bps = transferred / elapsed

    def check_cancelled(self):
        if self.cancel_event.is_set():
            raise ProcessCancelled("Cancelled by user")

    def render(self) -> str:
        lines = []
        if self.batch_label:
            lines.append(f"<b>{html.escape(self.batch_label)}</b>")
        lines.append(f"<b>{html.escape(self.title)}</b>")
        lines.append(f"<b>{html.escape(self.phase)}</b>")
        if self.total > 0:
            percent = min(100, int(self.current * 100 / self.total))
            lines.append(f"<code>{_progress_bar(self.current, self.total)}</code>  <b>{percent}%</b>")
            lines.append(f"{_format_bytes(self.current)} / {_format_bytes(self.total)}")
            if self.phase in {"Downloading", "Uploading to Telegram"}:
                if self.speed_bps > 0:
                    speed = f"{_format_bytes(self.speed_bps)}/s"
                    remaining = max(0, self.total - self.current) / self.speed_bps
                    eta = _format_duration(remaining)
                else:
                    speed = "Calculating…"
                    eta = "Calculating…"
                lines.append(f"Speed: <b>{speed}</b>  •  ETA: <b>{eta}</b>")
        else:
            lines.append(f"<code>{_progress_bar(0, 0)}</code>  Waiting for progress data…")
        if self.cancel_event.is_set():
            lines.append("<b>Cancellation requested… stopping safely.</b>")
        lines.append(f"<i>Auto-refresh: every {PROGRESS_REFRESH_SECONDS}s</i>")
        return "\n".join(lines)

    def keyboard(self):
        buttons = [InlineKeyboardButton("↻ Refresh", callback_data="progress:refresh")]
        if not self.cancel_event.is_set():
            buttons.append(InlineKeyboardButton("✖ Cancel", callback_data="progress:cancel"))
        return InlineKeyboardMarkup([buttons])

    async def refresh(self):
        if self.closed:
            return
        async with self.lock:
            try:
                await self.message.edit_text(
                    self.render(), parse_mode="HTML", reply_markup=self.keyboard()
                )
            except BadRequest as exc:
                if "Message is not modified" not in str(exc):
                    log.debug("Progress message edit skipped: %s", exc)
            except Exception:
                log.exception("Could not refresh progress message")

    async def run_auto_refresh(self):
        try:
            while not self.closed:
                await asyncio.sleep(PROGRESS_REFRESH_SECONDS)
                await self.refresh()
        except asyncio.CancelledError:
            pass

    def start(self):
        if self.refresh_task is None:
            self.refresh_task = asyncio.create_task(self.run_auto_refresh())

    async def finish(self, text: str):
        self.closed = True
        if self.refresh_task:
            self.refresh_task.cancel()
            try:
                await self.refresh_task
            except asyncio.CancelledError:
                pass
        async with self.lock:
            try:
                await self.message.edit_text(text, parse_mode="HTML", reply_markup=None)
            except Exception:
                log.exception("Could not finalize progress message")


async def post_init(application: Application):
    client = create_uploader()
    await client.start()
    application.bot_data["wzgram"] = client
    application.bot_data["progress"] = {}
    application.bot_data["upload_settings"] = _load_upload_settings()
    log.info("WZGram MTProto uploader connected and ready; upload target=%s",
             application.bot_data["upload_settings"].get("upload_chat_id") or "source private chat")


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
        "Commands:\n/series [page] — browse the series index\n"
        "/setchannel @channel — set the upload channel (owner only)\n"
        "/setchannel — show current upload destination\n"
        "/clearchannel — return uploads to the sending private chat\n"
        "/start — show this help"
    )


async def set_channel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_owner(update):
        await update.message.reply_text("This command is available only to the configured owner in private chat.")
        return

    settings = context.application.bot_data.get("upload_settings", {"upload_chat_id": None})
    if not context.args:
        replied = update.message.reply_to_message
        origin = getattr(replied, "forward_origin", None) if replied else None
        forwarded_chat = getattr(origin, "chat", None) if origin else None
        if forwarded_chat is not None:
            target_ref = str(forwarded_chat.id)
        else:
            chat_id = settings.get("upload_chat_id")
            if chat_id is None:
                await update.message.reply_text(
                    "Upload destination: the private chat where you send the URL.\n"
                    "Set one with /setchannel @username or /setchannel -1001234567890.\n"
                    "You can also forward a message from the channel, then reply to that forwarded message with /setchannel."
                )
            else:
                try:
                    target = await context.bot.get_chat(chat_id)
                    label = f"@{target.username}" if target.username else (target.title or str(chat_id))
                    await update.message.reply_text(f"Current upload channel: {label} ({chat_id})")
                except Exception:
                    await update.message.reply_text(f"Configured upload channel ID: {chat_id}")
            return
    else:
        target_ref = context.args[0].strip()

    try:
        target = await context.bot.get_chat(target_ref)
        if target.type != "channel":
            raise ValueError("That destination is not a channel.")
        member = await context.bot.get_chat_member(target.id, context.bot.id)
        if member.status not in ("administrator", "creator") or not getattr(member, "can_post_messages", False):
            raise ValueError("Add the bot as a channel administrator with permission to post messages.")
        _save_upload_settings(target.id)
        settings["upload_chat_id"] = target.id
        context.application.bot_data["upload_settings"] = settings
        label = f"@{target.username}" if target.username else (target.title or str(target.id))
        await update.message.reply_text(f"✅ Upload channel set to {label} ({target.id}). New videos will be sent there.")
    except Exception as exc:
        await update.message.reply_text(f"Could not set that channel: {html.escape(str(exc)[:300])}")

async def clear_channel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_owner(update):
        await update.message.reply_text("This command is available only to the configured owner in private chat.")
        return
    settings = context.application.bot_data.setdefault("upload_settings", {"upload_chat_id": None})
    settings["upload_chat_id"] = None
    _save_upload_settings(None)
    await update.message.reply_text("✅ Upload destination cleared. Videos will go to the private chat where you send the URL.")


def _upload_destination(application, source_chat_id: int) -> int:
    settings = application.bot_data.get("upload_settings", {})
    return int(settings.get("upload_chat_id") or source_chat_id)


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
            "title": data["title"], "url": data["url"], "episodes": selected,
        }
        lines = [f"<b>{html.escape(data['title'])}</b>", f"Found <b>{len(episodes)}</b> episode(s)."]
        if len(episodes) > MAX_SERIES_EPISODES:
            lines.append(f"Only the first {MAX_SERIES_EPISODES} episodes can be queued in one batch.")
        lines.append("")
        for index, episode in enumerate(selected, 1):
            lines.append(
                f'{index}. <a href="{html.escape(episode["url"], quote=True)}">'
                f'{html.escape(episode["title"])}</a>'
            )
        lines.append("\nChoose Download All to process them sequentially.")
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


async def process_episode(client, chat_id: int, episode: dict, status, application, index=None, total=None, requester_id=None):
    downloaded_path = None
    title = episode.get("title") or "WatchHentai episode"
    url = episode["url"]
    batch_label = f"Episode {index}/{total}" if index is not None else ""
    reporter = ProgressReporter(status, title, batch_label, requester_id=requester_id)
    progress_map = application.bot_data["progress"]
    progress_map[status.message_id] = reporter
    reporter.start()
    try:
        reporter.set("Reading episode metadata")
        await reporter.refresh()
        metadata = await asyncio.to_thread(scrape_page_metadata, url)
        reporter.check_cancelled()
        title = metadata["title"] or title
        reporter.title = title
        reporter.set("Resolving website Download button")
        await reporter.refresh()
        download_url = await asyncio.to_thread(extract_download_url, url)
        reporter.check_cancelled()

        def on_download_progress(current, expected):
            reporter.check_cancelled()
            # Update in-memory progress; the reporter edits Telegram every 10 seconds.
            reporter.set("Downloading", current, expected)

        reporter.set("Downloading", 0, 0)
        await reporter.refresh()
        await status.get_bot().send_chat_action(chat_id, ChatAction.UPLOAD_VIDEO)
        downloaded_path, _info = await download_video(
            download_url, os.getenv("DOWNLOAD_DIR", "downloads"),
            referer=url, title=title, progress_callback=on_download_progress,
        )
        size = file_size_mb(downloaded_path)
        max_size = float(os.getenv("MAX_FILE_SIZE_MB", "1900"))
        if size > max_size:
            raise DownloadError(
                f"Downloaded file is {size:.1f} MB; configured limit is {max_size:.0f} MB."
            )

        def on_upload_progress(current, expected):
            reporter.check_cancelled()
            reporter.set("Uploading to Telegram", current, expected)

        reporter.set("Preparing Telegram upload", 0, os.path.getsize(downloaded_path))
        await reporter.refresh()
        reporter.check_cancelled()
        await upload_video(
            client, chat_id, downloaded_path, title, url,
            progress=on_upload_progress,
        )
        reporter.check_cancelled()
        cleanup_download(downloaded_path)
        await reporter.finish(
            f"✅ <b>Uploaded successfully</b>\n{html.escape(title)}"
        )
        return True, title, None
    except ProcessCancelled:
        if downloaded_path:
            cleanup_download(downloaded_path)
        log.info("Episode processing cancelled by user: %s", url)
        await reporter.finish(f"⛔ <b>Process cancelled</b>\n{html.escape(title)}")
        return False, title, "Cancelled"
    except Exception as exc:
        log.exception("Episode processing failed: %s", url)
        await reporter.finish(
            f"❌ <b>Episode failed</b>\n{html.escape(title)}\n{html.escape(str(exc)[:500])}"
        )
        return False, title, str(exc)[:350]
    finally:
        progress_map.pop(status.message_id, None)


async def progress_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    reporter = context.application.bot_data.get("progress", {}).get(query.message.message_id)
    if not reporter:
        await query.answer("This process is no longer active.", show_alert=True)
        return
    if reporter.requester_id is not None and query.from_user.id != reporter.requester_id:
        await query.answer("Only the person who started this process can cancel it.", show_alert=True)
        return
    reporter.cancel_event.set()
    await query.answer("Cancellation requested. Stopping safely…")
    await reporter.refresh()


async def progress_refresh_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("Progress refreshed")
    reporter = context.application.bot_data.get("progress", {}).get(query.message.message_id)
    if reporter:
        await reporter.refresh()
    else:
        await query.edit_message_reply_markup(reply_markup=None)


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
    source_chat_id = update.effective_chat.id
    chat_id = _upload_destination(context.application, source_chat_id)
    successes, failures = [], []
    client = context.application.bot_data["wzgram"]
    try:
        await query.edit_message_text(
            f"Starting <b>{html.escape(pending['title'])}</b>\n"
            f"Queued: {len(episodes)} episode(s). Processing one at a time.",
            parse_mode="HTML",
        )
        for index, episode in enumerate(episodes, 1):
            ok, title, error = await process_episode(
                client, chat_id, episode, query.message, context.application,
                index=index, total=len(episodes), requester_id=update.effective_user.id,
            )
            if error == "Cancelled":
                break
            (successes if ok else failures).append(title if ok else (title, error))

        cancelled = len(successes) + len(failures) < len(episodes)
        not_processed = len(episodes) - len(successes) - len(failures)
        lines = [
            f"{'⛔ <b>Series batch cancelled:</b>' if cancelled else '🏁 <b>Series batch finished:'} {html.escape(pending['title'])}</b>",
            f"Successful: <b>{len(successes)}</b>",
            f"Failed: <b>{len(failures)}</b>",
        ]
        if cancelled:
            lines.append(f"Cancelled / not started: <b>{not_processed}</b>")
        if successes:
            lines.extend(["", "<b>Uploaded</b>"])
            lines.extend(f"• {html.escape(title)}" for title in successes[:20])
        if failures:
            lines.extend(["", "<b>Failed</b>"])
            lines.extend(f"• {html.escape(title)} — {html.escape(error)}" for title, error in failures[:20])
        await query.message.edit_text("\n".join(lines), parse_mode="HTML", reply_markup=None)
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
    if urlparse(url).path.startswith("/series/"):
        await show_series_details(update, context, url)
        return

    status = await update.message.reply_text("Preparing episode…")
    client = context.application.bot_data["wzgram"]
    upload_chat_id = _upload_destination(context.application, update.effective_chat.id)
    ok, title, error = await process_episode(
        client, upload_chat_id, {"url": url}, status, context.application,
        requester_id=update.effective_user.id,
    )
    if not ok:
        log.warning("Single episode failed: %s", error)


def main():
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token or token == "YOUR_TELEGRAM_BOT_TOKEN":
        raise RuntimeError("Set BOT_TOKEN in your environment.")
    app = (
        Application.builder().token(token)
        .post_init(post_init).post_shutdown(post_shutdown).build()
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("series", series_command))
    app.add_handler(CommandHandler("setchannel", set_channel_command))
    app.add_handler(CommandHandler("clearchannel", clear_channel_command))
    app.add_handler(CallbackQueryHandler(series_download_callback, pattern=r"^series:(all|cancel)$"))
    app.add_handler(CallbackQueryHandler(progress_refresh_callback, pattern=r"^progress:refresh$"))
    app.add_handler(CallbackQueryHandler(progress_cancel_callback, pattern=r"^progress:cancel$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url))
    log.info("WatchHentai bot starting")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
