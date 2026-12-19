# © Heroku Your Profile
# Send saved profiles using native Rich Messages when supported,
# with a regular Telegram message fallback for older Heroku builds.

import html
import io
import logging
import secrets
import re
import time
from pathlib import Path

from herokutl.tl.custom import Message

from .. import loader, main, utils

logger = logging.getLogger(__name__)

MAX_PROFILE_MEDIA_SIZE = 20 * 1024 * 1024


@loader.tds
class YourProfileMod(loader.Module):
    """Create, display and delete a Telegram profile."""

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
        """[text] | Save a profile. Reply to a photo/video to attach it."""
        text = utils.get_args_raw(message)
        reply = await message.get_reply_message()
        media_message = reply if reply and reply.media else (
            message if getattr(message, "media", None) else None
        )

        if not text and not media_message:
            await utils.answer(
                message,
                "Укажи текст профиля или ответь командой на фото/видео.\n\n"
                "Пример:\n<code>.setprofile Мой профиль\nИмя: Максим\nГород: Вена</code>",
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

    async def _render_placeholders(self, template: str, started_ns: int) -> str:
        """Resolve registered Heroku placeholders and the built-in {ping} value."""
        matches = set(re.findall(r"{(\\w+)}", template))
        data = {}

        # HerokuInfo calculates {ping} itself; it is not part of the global
        # custom-placeholder registry, so handle it explicitly here.
        if "ping" in matches:
            data["ping"] = round((time.perf_counter_ns() - started_ns) / 1_000_000, 3)

        # Other placeholders (for example {uptime}) are registered by loaded
        # modules and resolved by Heroku's own placeholder manager.
        try:
            data = await utils.get_placeholders(data, template)
        except Exception:
            logger.exception("Failed to resolve registered Heroku placeholders")

        def replace(match):
            key = match.group(1)
            if key in data:
                return str(data[key])
            # Keep unknown placeholders visible instead of raising KeyError.
            return match.group(0)

        return re.sub(r"{(\\w+)}", replace, template)

    async def _send_rich(self, peer, markdown):
        """Try the native MTProto Rich Message method."""
        from herokutl.tl import functions, types

        rich_constructor = getattr(types, "InputRichMessageMarkdown", None)
        send_request = getattr(functions.messages, "SendMessageRequest", None)
        if rich_constructor is None or send_request is None:
            raise RuntimeError("Эта версия herokutl не поддерживает Rich Messages")

        request = send_request(
            peer=peer,
            message=markdown or " ",
            random_id=secrets.randbits(63) or 1,
            no_webpage=True,
            rich_message=rich_constructor(markdown=markdown),
        )
        return await self._client(request)

    async def _send_profile_text(self, peer, text):
        """Use Rich Messages if available; otherwise send ordinary text."""
        try:
            await self._send_rich(peer, text)
            return True
        except Exception:
            logger.warning(
                "Native Rich Message failed; using regular message fallback",
                exc_info=True,
            )

        try:
            await self._client.send_message(peer, text, parse_mode="md")
            return False
        except Exception:
            logger.warning("Markdown fallback failed; sending unformatted text", exc_info=True)

        await self._client.send_message(peer, text, parse_mode=None)
        return False

    @loader.command()
    async def profile(self, message: Message):
        """Send your saved profile."""
        started_ns = time.perf_counter_ns()
        template = self.get("profile_text", "") or ""
        media_path = self.get("media_path")

        if not template and not media_path:
            await utils.answer(
                message,
                "У тебя ещё нет профиля. Создай его командой <code>.setprofile</code>.",
            )
            return

        try:
            sent_anything = False

            if media_path:
                path = Path(media_path)
                if path.is_file():
                    with path.open("rb") as file_obj:
                        media = io.BytesIO(file_obj.read())
                    media.name = self.get("media_name") or path.name
                    await self._client.send_file(message.peer_id, media)
                    sent_anything = True
                else:
                    self.set("media_path", None)
                    self.set("media_name", None)
                    logger.warning("Saved profile media file is missing: %s", path)

            used_rich = True
            if template:
                text = await self._render_placeholders(template, started_ns)
                peer = await self._client.get_input_entity(message.peer_id)
                used_rich = await self._send_profile_text(peer, text)
                sent_anything = True

            if not sent_anything:
                await utils.answer(
                    message,
                    "❌ Файл профиля не найден. Добавь фото или видео заново через .setprofile.",
                )
                return

            if template and not used_rich:
                await utils.answer(
                    message,
                    "ℹ️ Профиль отправлен обычным сообщением, потому что нативные Rich Messages "
                    "не поддерживаются текущей версией Heroku.",
                )

            if message.out:
                await message.delete()

        except Exception as exc:
            logger.exception("Failed to send saved profile")
            await utils.answer(
                message,
                "❌ Не удалось отправить профиль. Ошибка: "
                f"<code>{html.escape(str(exc)[:300])}</code>",
            )

    @loader.command()
    async def delprofile(self, message: Message):
        """Delete your saved profile."""
        self._remove_saved_media()
        self.set("profile_text", None)
        await utils.answer(message, "🗑 Профиль удалён.")
