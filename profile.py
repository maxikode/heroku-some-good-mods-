# © Heroku Your Profile
# Native Telegram Rich Messages over MTProto.
# Compatible with Heroku Userbot using herokutl >= 2.2.2.

import io
import logging
import secrets
from pathlib import Path

from herokutl.tl.custom import Message

from .. import loader, main, utils

logger = logging.getLogger(__name__)

MAX_PROFILE_MEDIA_SIZE = 20 * 1024 * 1024


@loader.tds
class YourProfileMod(loader.Module):
    """Create, display and delete a native Telegram Rich Message profile."""

    strings = {"name": "YourProfile"}

    def _profile_dir(self) -> Path:
        path = Path(main.BASE_DIR) / "profile_data"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _remove_saved_media(self):
        old_path = self.get("media_path")
        if old_path:
            try:
                Path(old_path).unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove previous profile media", exc_info=True)

        self.set("media_path", None)
        self.set("media_name", None)

    @loader.command()
    async def setprofile(self, message: Message):
        """[rich Markdown] | Save a Rich Message profile. Reply to photo/video to attach it."""
        text = utils.get_args_raw(message)
        reply = await message.get_reply_message()
        media_message = reply if reply and reply.media else (
            message if getattr(message, "media", None) else None
        )

        if not text and not media_message:
            await utils.answer(
                message,
                "Укажи содержимое профиля или ответь командой на фото/видео.\n\n"
                "Поддерживается нативная разметка Telegram Rich Messages: заголовки, "
                "таблицы с колонками, списки, цитаты, разделители и другие блоки.\n"
                "Пример:\n<code>.setprofile # Мой профиль\n\n"
                "| Имя | Город |\n|---|---|\n| Максим | Вена |</code>",
            )
            return

        if media_message:
            try:
                media_bytes = await media_message.download_media(bytes)
                if not media_bytes:
                    raise ValueError("Telegram did not return media bytes")
                if len(media_bytes) > MAX_PROFILE_MEDIA_SIZE:
                    await utils.answer(message, "Файл слишком большой. Максимум — 20 МБ.")
                    return

                file_info = getattr(media_message, "file", None)
                mime_type = getattr(file_info, "mime_type", None) or ""
                original_name = getattr(file_info, "name", None) or ""
                ext = Path(original_name).suffix.lower()

                if ext not in {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov", ".m4v"}:
                    if mime_type.startswith("video/"):
                        ext = ".mp4"
                    elif mime_type == "image/png":
                        ext = ".png"
                    elif mime_type == "image/webp":
                        ext = ".webp"
                    else:
                        ext = ".jpg"

                target = self._profile_dir() / f"profile_{self.tg_id}{ext}"
                temporary = target.with_suffix(target.suffix + ".tmp")
                temporary.write_bytes(media_bytes)
                temporary.replace(target)

                old_path = self.get("media_path")
                if old_path and Path(old_path) != target:
                    try:
                        Path(old_path).unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not remove old profile media", exc_info=True)

                self.set("media_path", str(target))
                self.set("media_name", target.name)
            except Exception:
                logger.exception("Failed to save profile media")
                await utils.answer(message, "Не удалось сохранить фото или видео.")
                return

        if text:
            self.set("profile_text", text)
        elif self.get("profile_text") is None:
            self.set("profile_text", "")

        await utils.answer(
            message,
            "✅ Профиль сохранён. Отправить его можно командой <code>.profile</code>.",
        )

    async def _send_rich(self, peer, markdown):
        """Send an actual MTProto Rich Message, not a plain-text imitation."""
        from herokutl.tl import functions, types

        rich_constructor = getattr(types, "InputRichMessageMarkdown", None)
        send_request = getattr(functions.messages, "SendMessageRequest", None)
        if rich_constructor is None or send_request is None:
            raise RuntimeError(
                "Установленная herokutl не содержит MTProto Rich Messages. "
                "Нужна версия 2.2.2 или новее."
            )

        rich_message = rich_constructor(markdown=markdown)
        request = send_request(
            peer=peer,
            message="",
            random_id=secrets.randbits(63) or 1,
            rich_message=rich_message,
        )
        return await self._client(request)

    @loader.command()
    async def profile(self, message: Message):
        """Send your saved profile as a native Telegram Rich Message."""
        text = self.get("profile_text", "") or ""
        media_path = self.get("media_path")

        if not text and not media_path:
            await utils.answer(
                message,
                "У тебя ещё нет профиля. Создай его командой <code>.setprofile</code>.",
            )
            return

        try:
            if media_path:
                path = Path(media_path)
                if path.is_file():
                    with path.open("rb") as file_obj:
                        media = io.BytesIO(file_obj.read())
                    media.name = self.get("media_name") or path.name
                    await self._client.send_file(message.peer_id, media)
                else:
                    self.set("media_path", None)
                    self.set("media_name", None)

            if text:
                peer = await self._client.get_input_entity(message.peer_id)
                await self._send_rich(peer, text)

            if message.out:
                await message.delete()

        except Exception as exc:
            logger.exception("Failed to send native Rich Message profile")
            error_text = str(exc)
            if "RICH_MESSAGE_UNSUPPORTED" in error_text:
                await utils.answer(
                    message,
                    "Telegram отклонил Rich Message для этого аккаунта. "
                    "Проверь поддержку функции и наличие Telegram Premium.",
                )
            else:
                await utils.answer(
                    message,
                    "Не удалось отправить Rich Message. "
                    "Проверь версию herokutl (нужна 2.2.2+) и журнал Heroku.",
                )

    @loader.command()
    async def delprofile(self, message: Message):
        """Delete your saved profile."""
        self._remove_saved_media()
        self.set("profile_text", None)
        await utils.answer(message, "🗑 Профиль удалён.")
