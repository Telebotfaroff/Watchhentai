from telegram import Bot


async def upload_video(bot: Bot, chat_id: int, video_path: str, title: str, source_url: str):
    caption = f"<b>{title}</b>\n\n<a href=\"{source_url}\">Source page</a>"
    with open(video_path, "rb") as video:
        return await bot.send_video(
            chat_id=chat_id,
            video=video,
            caption=caption[:1024],
            parse_mode="HTML",
            supports_streaming=True,
            read_timeout=300,
            write_timeout=300,
            connect_timeout=30,
        )
