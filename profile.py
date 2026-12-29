# © Heroku Your Profile
"""Save and send a personal profile with optional photo/video."""

import html
import logging
import re
import time
from pathlib import Path

from herokutl.tl.custom import Message

from .. import loader, main, utils

logger = logging.getLogger(__name__)
MAX_PROFILE_MEDIA_SIZE = 20 * 1024 * 1024
ALLOWED_MEDIA_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov", ".m4v"}


@loader.tds
class YourProfileMod(loader.Module):
    """Create, display and delete a Telegram profile."""

    strings = {"name": "YourProfile"}

    def _profile_dir(self) -> Path:
        path = Path(main.BASE_DIR) / "profile_data"
        path.mkdir(parents=True, exist_ok=True)
        return path

    async def _reply(self, message: Message, text: str):
        """Always send a new reply; do not edit/replace the user's command."""
        try:
            return await message.respond(
                text, parse_mode="html", link_preview=False
            )
        except Exception:
            logger.warning("HTML profile reply failed; retrying as plain text", exc_info=True)
            return await message.respond(text, parse_mode=None, link_preview=False)

    async def _render_profile(self, template: str, started_at: float) -> str:
        """Resolve registered Heroku placeholders and the local {ping} placeholder."""
        keys = set(re.findall(r"\{(\w+)\}", template))
        values = {}
        if "ping" in keys:
            values["ping"] = round((time.perf_counter() - started_at) * 1000, 3)

        try:
            values = await utils.get_placeholders(values, template)
        except Exception:
            logger.exception("Could not resolve custom profile placeholders")

        def replace(match):
            key = match.group(1)
            return str(values[key]) if key in values else match.group(0)

        return re.sub(r"\{(\w+)\}", replace, template)

    def _tester_module(self):
        """Return Heroku's built-in Tester module, which owns the .ping command."""
        try:
            tester = self.lookup("Tester")
        except Exception:
            logger.exception("Could not look up the built-in Tester module")
            return None
        if tester is None or not getattr(tester, "config", None):
            return None
        try:
            tester.config["custom_message"]
        except (KeyError, TypeError, AttributeError):
            return None
        return tester

    def _is_profile_owner(self, message: Message) -> bool:
        """Only accept profile/ping configuration from the account owner."""
        sender_id = getattr(message, "sender_id", None)
        owner_id = getattr(self, "tg_id", None)
        return bool(getattr(message, "out", False)) and sender_id is not None and owner_id is not None and int(sender_id) == int(owner_id)

    @loader.command()
    async def setping(self, message: Message):
        """[HTML template] | Set the built-in .ping response text."""
        if not self._is_profile_owner(message):
            await self._reply(message, "⛔ Настраивать ответ .ping может только владелец аккаунта.")
            return

        # Keep Telegram entities (including premium custom emoji) as HTML.
        try:
            template = utils.get_args_html(message).strip()
        except (AttributeError, TypeError):
            template = utils.get_args_raw(message).strip()

        if not template:
            await self._reply(
                message,
                "Укажи HTML-шаблон после команды. Пример:\n"
                "<code>.setping &lt;tg-emoji emoji-id=5920515922505765329&gt;⚡️&lt;/tg-emoji&gt; "
                "&lt;b&gt;𝙿𝚒𝚗𝚐: &lt;/b&gt;&lt;code&gt;{ping}&lt;/code&gt;&lt;b&gt; 𝚖𝚜 &lt;/b&gt;\n"
                "&lt;tg-emoji emoji-id=5900104897885376843&gt;🕓&lt;/tg-emoji&gt;"
                " &lt;b&gt;𝚄𝚙𝚝𝚒𝚖𝚎: &lt;/b&gt;&lt;code&gt;{uptime}&lt;/code&gt;</code>\n\n"
                "Плейсхолдеры: <code>{ping}</code>, <code>{uptime}</code>, "
                "<code>{ping_hint}</code>, <code>{hostname}</code>, "
                "<code>{user}</code>, <code>{platform}</code>, <code>{img}</code>. "
                "Другие стандартные плейсхолдеры Heroku тоже могут поддерживаться."
            )
            return

        if len(template) > 3500:
            await self._reply(message, "❌ Шаблон слишком длинный. Максимум — 3500 символов.")
            return

        try:
            # Validate Python-style format braces without restricting Heroku's own placeholders.
            import string
            list(string.Formatter().parse(template))
        except ValueError as exc:
            await self._reply(
                message,
                "❌ Проверь фигурные скобки в шаблоне: <code>"
                + html.escape(str(exc)[:200]) + "</code>",
            )
            return

        if "{ping}" not in template or "{uptime}" not in template:
            await self._reply(
                message,
                "❌ Добавь в шаблон оба обязательных плейсхолдера: "
                "<code>{ping}</code> и <code>{uptime}</code>.",
            )
            return

        tester = self._tester_module()
        if tester is None:
            await self._reply(
                message,
                "❌ Не найден встроенный модуль Tester или параметр custom_message. "
                "Проверь, что встроенный модуль Tester загружен.",
            )
            return

        try:
            tester.config["custom_message"] = template
            await self._reply(
                message,
                "✅ Пользовательский текст для <code>.ping</code> сохранён.\n"
                "Настройка записана в конфигурацию встроенного модуля Tester.",
            )
        except Exception as exc:
            logger.exception("Could not save custom .ping template")
            await self._reply(
                message,
                "❌ Не удалось сохранить шаблон: <code>"
                + html.escape(str(exc)[:250]) + "</code>",
            )

    @loader.command()
    async def showping(self, message: Message):
        """Show the current custom .ping response template."""
        if not self._is_profile_owner(message):
            await self._reply(message, "⛔ Смотреть настройки .ping может только владелец аккаунта.")
            return
        tester = self._tester_module()
        if tester is None:
            await self._reply(message, "❌ Встроенный модуль Tester не найден.")
            return
        template = str(tester.config["custom_message"] or "")
        await self._reply(
            message,
            "📝 <b>Текущий шаблон .ping:</b>\n<pre>"
            + html.escape(template[:6000]) + "</pre>",
        )

    @loader.command()
    async def resetping(self, message: Message):
        """Restore the default Heroku .ping response template."""
        if not self._is_profile_owner(message):
            await self._reply(message, "⛔ Сбрасывать настройки .ping может только владелец аккаунта.")
            return
        tester = self._tester_module()
        if tester is None:
            await self._reply(message, "❌ Встроенный модуль Tester не найден.")
            return
        tester.config["custom_message"] = (
            '<tg-emoji emoji-id=5920515922505765329>⚡️</tg-emoji> '
            '<b>𝙿𝚒𝚗𝚐: </b><code>{ping}</code><b> 𝚖𝚜 </b>\\n'
            '<tg-emoji emoji-id=5900104897885376843>🕓</tg-emoji>'
            '<b> 𝚄𝚙𝚝𝚒𝚖𝚎: </b><code>{uptime}</code>'
        )
        await self._reply(message, "↩️ Примерный шаблон с ⚡️ и 🕓 восстановлен.")

    @loader.command()
    async def setprofile(self, message: Message):
        """[text] | Save profile text. Reply to a photo/video to attach it."""
        text = utils.get_args_raw(message) or ""
        try:
            reply = await message.get_reply_message()
            media_message = reply if reply and getattr(reply, "media", None) else (
                message if getattr(message, "media", None) else None
            )

            if not text and not media_message:
                await self._reply(
                    message,
                    "Укажи текст профиля или ответь командой на фото/видео.\n\n"
                    "Пример: <code>.setprofile\nИмя: ...\nО себе: ...</code>",
                )
                return

            if media_message:
                raw = await media_message.download_media(bytes)
                if not raw:
                    raise ValueError("Telegram не вернул содержимое медиафайла")
                if len(raw) > MAX_PROFILE_MEDIA_SIZE:
                    await self._reply(message, "Файл слишком большой. Максимум — 20 МБ.")
                    return

                info = getattr(media_message, "file", None)
                mime = getattr(info, "mime_type", "") or ""
                filename = getattr(info, "name", "") or ""
                ext = Path(filename).suffix.lower()
                if ext not in ALLOWED_MEDIA_EXTENSIONS:
                    if mime.startswith("video/"):
                        ext = ".mp4"
                    elif mime == "image/png":
                        ext = ".png"
                    elif mime == "image/webp":
                        ext = ".webp"
                    else:
                        ext = ".jpg"

                target = self._profile_dir() / f"profile_{self.tg_id}{ext}"
                temp = target.with_suffix(target.suffix + ".tmp")
                temp.write_bytes(raw)
                temp.replace(target)

                previous = self.get("media_path")
                if previous and Path(previous) != target:
                    try:
                        Path(previous).unlink(missing_ok=True)
                    except OSError:
                        logger.warning("Could not remove previous profile media", exc_info=True)

                self.set("media_path", str(target))
                self.set("media_name", target.name)

            if text:
                self.set("profile_text", text)
            elif self.get("profile_text") is None:
                self.set("profile_text", "")

            await self._reply(
                message,
                "✅ Профиль сохранён. Отправить его можно командой <code>.profile</code>.",
            )
        except Exception as exc:
            logger.exception("Failed to save profile")
            await self._reply(
                message,
                "❌ Не удалось сохранить профиль: <code>"
                + html.escape(str(exc)[:250]) + "</code>",
            )

    @loader.command()
    async def profile(self, message: Message):
        """Send your saved profile."""
        started_at = time.perf_counter()
        template = self.get("profile_text", "") or ""
        media_path = self.get("media_path")

        if not template and not media_path:
            await self._reply(
                message,
                "Профиль ещё не создан. Сначала используй <code>.setprofile</code>.",
            )
            return

        sent = False
        try:
            if media_path:
                path = Path(media_path)
                if path.is_file():
                    # Reply in the same chat and keep the original .profile command intact.
                    await self._client.send_file(
                        message.peer_id, str(path), reply_to=message.id
                    )
                    sent = True
                else:
                    self.set("media_path", None)
                    self.set("media_name", None)
                    logger.warning("Saved profile media file is missing: %s", path)

            if template:
                rendered = await self._render_profile(template, started_at)
                await self._reply(message, rendered)
                sent = True

            if not sent:
                await self._reply(
                    message,
                    "Файл профиля не найден. Добавь фото/видео заново через <code>.setprofile</code>.",
                )
        except Exception as exc:
            logger.exception("Failed to send saved profile")
            # Do not use utils.answer here: for outgoing commands it edits the command itself.
            try:
                await self._reply(
                    message,
                    "❌ Не удалось отправить профиль: <code>"
                    + html.escape(str(exc)[:250]) + "</code>",
                )
            except Exception:
                logger.exception("Could not send profile error reply")

    @loader.command()
    async def id_emoj(self, message: Message):
        """[premium emoji] | Replace this command with the Custom Emoji ID."""
        try:
            entities = getattr(message, "entities", None) or []
            custom_emoji_entities = [
                entity for entity in entities
                if type(entity).__name__ == "MessageEntityCustomEmoji"
                and getattr(entity, "document_id", None) is not None
            ]

            if not custom_emoji_entities:
                await message.edit(
                    "❌ Не найден Premium Custom Emoji. Отправь <code>.id_emoj</code> "
                    "вместе с премиум-эмодзи."
                )
                return

            emoji_ids = [str(entity.document_id) for entity in custom_emoji_entities]
            output = "\n".join(f"<code>{html.escape(emoji_id)}</code>" for emoji_id in emoji_ids)
            await message.edit(
                "🆔 ID эмодзи:\n" + output,
                parse_mode="html",
                link_preview=False,
            )
        except Exception as exc:
            logger.exception("Failed to get custom emoji ID")
            try:
                await message.edit(
                    "❌ Ошибка: <code>" + html.escape(str(exc)[:200]) + "</code>",
                    parse_mode="html",
                )
            except Exception:
                logger.exception("Could not edit .id_emoj command")

    @loader.command()
    async def delprofile(self, message: Message):
        """Delete your saved profile."""
        old_path = self.get("media_path")
        if old_path:
            try:
                Path(old_path).unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove profile media", exc_info=True)
        self.set("media_path", None)
        self.set("media_name", None)
        self.set("profile_text", None)
        await self._reply(message, "🗑 Профиль удалён.")
