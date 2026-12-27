# WatchHentai Telegram Bot

A Python Telegram bot with four parts:

1. **Website scraper** — reads the WatchHentai series index and individual episode metadata.
2. **URL parser** — validates WatchHentai series and episode URLs.
3. **Download manager** — resolves the site's own Download button and streams the resulting MP4 URL to disk.
4. **Telegram uploader** — uploads videos through WZGram MTProto, with a configured limit below 2 GB.

## Setup

1. Create a Telegram bot with BotFather and copy its token.
2. Obtain Telegram API credentials (`API_ID` and `API_HASH`) from `my.telegram.org`.
3. Copy `.env.example` to `.env` and set `BOT_TOKEN`, `API_ID`, and `API_HASH`. Set `WZGRAM_PROXY` only if your host needs an HTTP, SOCKS4, or SOCKS5 proxy for Telegram MTProto.
4. Install Python 3.11+.
5. Install dependencies: `pip install -r requirements.txt`
6. Run: `python bot.py`

Keep the credentials private. Do not commit the `.env` file.

## Commands

- `/start` — help
- `/series` — list series from the first index page
- `/series 2` — list another index page

Send a supported WatchHentai series or episode URL to inspect it. For an episode page, the bot resolves the website's Download button, downloads the MP4, and uploads it using WZGram MTProto.

## Upload behavior

- Uploads use WZGram's MTProto client, not the Telegram Bot API `send_video` method.
- Before upload, FFmpeg extracts the real duration and frame dimensions and generates a JPEG thumbnail. These are passed to Telegram together with the original filename and streaming support.
- The default maximum is 1,900 MB to leave a margin below the 2 GB upload ceiling. Change `MAX_FILE_SIZE_MB` if needed, without exceeding the Telegram account/client limit.
- The WZGram client is started with the bot and stopped during shutdown.
- `WZGRAM_PROXY` is optional; it supports `socks4://`, `socks5://`, and `http://` proxy URLs, including proxy authentication.
- Temporary files are deleted only after Telegram confirms a successful upload. Failed uploads retain the file for troubleshooting.

## Notes

- Series listing is paginated; each request reads only the requested page.
- The site may change its HTML structure or media delivery.
- No dashboard or database is included.
