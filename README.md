# WatchHentai Telegram Bot

A small Python Telegram bot with four parts:

1. **Website scraper** — reads the WatchHentai series index and individual page metadata.
2. **URL parser** — validates WatchHentai series and episode URLs.
3. **Download manager** — downloads a submitted page with yt-dlp.
4. **Telegram uploader** — sends the downloaded video with a metadata caption and removes the temporary file after a successful upload.

## Setup

1. Create a Telegram bot with BotFather and copy its token.
2. Copy `.env.example` to `.env` and set `BOT_TOKEN`.
3. Install Python 3.11+ and FFmpeg.
4. Install dependencies: `pip install -r requirements.txt`
5. Run: `python bot.py`

## Commands

- `/start` — help
- `/series` — list series from the first index page
- `/series 2` — list another index page

Send a supported WatchHentai series or episode URL to inspect it. For an episode page, the bot attempts to download media through yt-dlp and upload it to Telegram.

## Notes

- Series listing is paginated; each request reads only the requested page.
- The site may change its HTML structure or media delivery. The scraper uses conservative link detection, and the downloader depends on yt-dlp being able to extract the page's media.
- Temporary files are retained when upload fails so the failure can be diagnosed; successful uploads are cleaned up.
- No dashboard or database is included.
