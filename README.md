# WatchHentai Telegram Bot

A Python Telegram bot with four parts:

1. **Website scraper** — reads the WatchHentai series index, series pages, and episode metadata.
2. **URL parser** — validates WatchHentai series and episode URLs.
3. **Download manager** — resolves the site's own Download button and streams the resulting MP4 URL to disk.
4. **Telegram uploader** — uploads videos through WZGram MTProto, with a configured limit below 2 GB.

## Setup

1. Create a Telegram bot with BotFather and copy its token.
2. Obtain Telegram API credentials (`API_ID` and `API_HASH`) from `my.telegram.org`.
3. Copy `.env.example` to `.env` and set `BOT_TOKEN`, `API_ID`, `API_HASH`, and `OWNER_ID` (your numeric Telegram user ID, required for channel-management commands). Set `WZGRAM_PROXY` only if your host needs an HTTP, SOCKS4, or SOCKS5 proxy for Telegram MTProto.
4. Install Python 3.11+.
5. Install dependencies: `pip install -r requirements.txt`
6. Run: `python bot.py`

Keep the credentials private. Do not commit the `.env` file.

## Commands

- `/start` — help
- `/series` — list series from the first index page
- `/series 2` — list another index page
- `/setchannel @channel` — set the channel where new videos are uploaded (owner only; bot must be an administrator with posting permission)
- `/setchannel` — show the current upload destination
- `/clearchannel` — return to uploading in the private chat where the URL was sent

Send an individual WatchHentai episode URL to download and upload that episode.

Send an individual `/series/...` URL to inspect its episode list. The bot shows a **Download All** button; selecting it processes up to 40 detected episodes sequentially. Each episode independently resolves the site's Download button, downloads the MP4, and uploads it through WZGram before moving to the next episode. A final summary lists successes and failures. Failed downloads/uploads are reported and the batch continues with the next episode; failed temporary downloads are retained for troubleshooting.

## Upload behavior

- Uploads use WZGram's MTProto client, not the Telegram Bot API `send_video` method.
- Before upload, FFmpeg extracts the real duration and frame dimensions and generates a JPEG thumbnail. These are passed to Telegram together with the original filename and streaming support.
- The default maximum is 1,900 MB to leave a margin below the 2 GB upload ceiling. Change `MAX_FILE_SIZE_MB` if needed, without exceeding the Telegram account/client limit.
- Uploads are serialized: only one video is sent at a time. The owner can set a persistent upload channel with `/setchannel @channel`; the setting is stored in the ignored local `upload_settings.json` file. The bot must be an administrator in that channel with permission to post. `/clearchannel` restores private-chat delivery.
- Download and Telegram upload progress are shown with a block progress bar, byte counts, and percentage when the transport reports a total size.
- Progress messages automatically refresh every 10 seconds and include manual Refresh and Cancel buttons. Cancel stops the active download or upload at the next transfer callback, cleans up the temporary file, and prevents the remaining episodes in a series batch from starting. Only the user who started the job can cancel it.
- The WZGram client is started with the bot and stopped during shutdown.
- `WZGRAM_PROXY` is optional; it supports `socks4://`, `socks5://`, and `http://` proxy URLs, including proxy authentication.
- Temporary video files are deleted only after Telegram confirms a successful upload. Failed uploads retain the file for troubleshooting.

## Notes

- Series index listing is paginated; each request reads only the requested page.
- A single series batch is capped at 40 episodes.
- The site may change its HTML structure or media delivery.
- No dashboard or database is included.
