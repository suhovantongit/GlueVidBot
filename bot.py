import asyncio
import logging
import os
import tempfile
from dataclasses import dataclass, field
from typing import Optional

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from processor import append_photo_to_video

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

DEFAULT_DURATION = 0.5
MAX_DURATION = 30.0


@dataclass
class UserSession:
    video_path: Optional[str] = None
    photo_path: Optional[str] = None
    duration: float = DEFAULT_DURATION
    processing: bool = False


sessions: dict[int, UserSession] = {}


def get_session(user_id: int) -> UserSession:
    if user_id not in sessions:
        sessions[user_id] = UserSession()
    return sessions[user_id]


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Привет! Я *GlueVidBot* 🎬\n\n"
        "Отправь мне *видео* и *фото* — я приклею фото в конец видео и верну результат.\n\n"
        "Порядок отправки не важен. Бот ждёт обе части и сразу обрабатывает.\n\n"
        "Команды:\n"
        "• /duration `<сек>` — длительность показа фото (по умолч. 0.5 с)\n"
        "• /status — текущие настройки\n"
        "• /reset — сбросить ожидающие файлы\n\n"
        "_Файлы > 20 МБ отправляйте как документ, не как медиа._",
        parse_mode="Markdown",
    )


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_user.id)
    has_video = "✅" if s.video_path else "⏳"
    has_photo = "✅" if s.photo_path else "⏳"
    await update.message.reply_text(
        f"*Настройки:*\n"
        f"Длительность фото: *{s.duration} с*\n\n"
        f"*Ожидающие файлы:*\n"
        f"{has_video} Видео\n"
        f"{has_photo} Фото",
        parse_mode="Markdown",
    )


async def cmd_duration(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_user.id)
    if not context.args:
        await update.message.reply_text(
            f"Текущая длительность: *{s.duration} с*\n"
            f"Используй: /duration `<секунды>` (например /duration 1.5)",
            parse_mode="Markdown",
        )
        return

    try:
        duration = float(context.args[0])
    except ValueError:
        await update.message.reply_text("Неверный формат. Пример: /duration 1.5")
        return

    if duration <= 0 or duration > MAX_DURATION:
        await update.message.reply_text(f"Длительность должна быть от 0.01 до {MAX_DURATION} с.")
        return

    s.duration = duration
    await update.message.reply_text(f"Длительность установлена: *{duration} с* ✅", parse_mode="Markdown")


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_user.id)
    _cleanup_session_files(s)
    s.video_path = None
    s.photo_path = None
    await update.message.reply_text("Ожидающие файлы сброшены. Начни заново — отправь видео и фото.")


def _cleanup_session_files(s: UserSession) -> None:
    for path in [s.video_path, s.photo_path]:
        if path and os.path.exists(path):
            try:
                os.unlink(path)
            except OSError:
                pass


async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_user.id)
    if s.processing:
        await update.message.reply_text("Подожди, уже идёт обработка...")
        return

    video = update.message.video or update.message.document
    if not video:
        return

    suffix = ".mp4"
    if hasattr(video, "file_name") and video.file_name:
        ext = os.path.splitext(video.file_name)[1]
        if ext:
            suffix = ext

    msg = await update.message.reply_text("⬇️ Загружаю видео...")
    try:
        tg_file = await context.bot.get_file(video.file_id)
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        await tg_file.download_to_drive(tmp.name)
        tmp.close()

        if s.video_path and os.path.exists(s.video_path):
            os.unlink(s.video_path)
        s.video_path = tmp.name
        await msg.edit_text("✅ Видео получено!" + (" Теперь отправь фото." if not s.photo_path else ""))
    except Exception as e:
        logger.error("Video download error: %s", e)
        await msg.edit_text("Ошибка загрузки видео. Попробуй ещё раз.")
        return

    await _try_process(update, context, s)


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = get_session(update.effective_user.id)
    if s.processing:
        await update.message.reply_text("Подожди, уже идёт обработка...")
        return

    if update.message.photo:
        photo = update.message.photo[-1]
        suffix = ".jpg"
    elif update.message.document and update.message.document.mime_type.startswith("image/"):
        photo = update.message.document
        suffix = os.path.splitext(update.message.document.file_name or ".jpg")[1] or ".jpg"
    else:
        return

    msg = await update.message.reply_text("⬇️ Загружаю фото...")
    try:
        tg_file = await context.bot.get_file(photo.file_id)
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        await tg_file.download_to_drive(tmp.name)
        tmp.close()

        if s.photo_path and os.path.exists(s.photo_path):
            os.unlink(s.photo_path)
        s.photo_path = tmp.name
        await msg.edit_text("✅ Фото получено!" + (" Теперь отправь видео." if not s.video_path else ""))
    except Exception as e:
        logger.error("Photo download error: %s", e)
        await msg.edit_text("Ошибка загрузки фото. Попробуй ещё раз.")
        return

    await _try_process(update, context, s)


async def _try_process(
    update: Update, context: ContextTypes.DEFAULT_TYPE, s: UserSession
) -> None:
    if not s.video_path or not s.photo_path:
        return

    s.processing = True
    video_path = s.video_path
    photo_path = s.photo_path
    duration = s.duration
    s.video_path = None
    s.photo_path = None

    proc_msg = await update.message.reply_text("⚙️ Обрабатываю видео, подожди...")
    output_path = None
    try:
        output_path = await append_photo_to_video(video_path, photo_path, duration)
        file_size = os.path.getsize(output_path)

        with open(output_path, "rb") as f:
            if file_size > 50 * 1024 * 1024:
                await context.bot.send_document(
                    chat_id=update.effective_chat.id,
                    document=f,
                    caption=f"✅ Готово! Фото в конце: {duration} с\n_(отправлено как файл из-за размера > 50 МБ)_",
                    parse_mode="Markdown",
                )
            else:
                await context.bot.send_video(
                    chat_id=update.effective_chat.id,
                    video=f,
                    caption=f"✅ Готово! Фото в конце: {duration} с",
                    supports_streaming=True,
                )
        await proc_msg.delete()

    except Exception as e:
        logger.error("Processing error: %s", e, exc_info=True)
        await proc_msg.edit_text(f"❌ Ошибка обработки:\n`{e}`", parse_mode="Markdown")
    finally:
        s.processing = False
        for path in [video_path, photo_path, output_path]:
            if path and os.path.exists(path):
                try:
                    os.unlink(path)
                except OSError:
                    pass


def main() -> None:
    token = os.environ.get("TELEGRAM_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_TOKEN environment variable is not set")

    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("duration", cmd_duration))
    app.add_handler(CommandHandler("reset", cmd_reset))

    app.add_handler(MessageHandler(filters.VIDEO, handle_video))
    app.add_handler(
        MessageHandler(
            filters.Document.VIDEO | filters.Document.Category("video"),
            handle_video,
        )
    )
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(
        MessageHandler(
            filters.Document.IMAGE,
            handle_photo,
        )
    )

    logger.info("GlueVidBot started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
