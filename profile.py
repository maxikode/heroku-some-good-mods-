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

    @loader.command()
    async def html_txt(self, message: Message):
        """Convert Telegram entities in the command arguments into reusable HTML."""
        try:
            raw = message.raw_text or message.message or ""
            match = re.match(r"^\S+\s+", raw)
            if not match:
                await self._reply(
                    message,
                    "Отправь текст после команды <code>.html_txt</code>.",
                )
                return

            # Telegram entity offsets are UTF-16 code units, not Python character
            # indexes. Build an exact map so emoji before/inside entities are safe.
            prefix = raw[:match.end()]
            body = raw[match.end():]
            prefix_units = len(prefix.encode("utf-16-le")) // 2
            body_units = len(body.encode("utf-16-le")) // 2

            def utf16_to_index(value: str, offset: int) -> int:
                units = 0
                for index, char in enumerate(value):
                    if units >= offset:
                        return index
                    units += 2 if ord(char) > 0xFFFF else 1
                return len(value)

            wrappers = {
                "MessageEntityBold": ("<b>", "</b>"),
                "MessageEntityItalic": ("<i>", "</i>"),
                "MessageEntityUnderline": ("<u>", "</u>"),
                "MessageEntityStrike": ("<s>", "</s>"),
                "MessageEntitySpoiler": ('<tg-spoiler>', "</tg-spoiler>"),
                "MessageEntityCode": ("<code>", "</code>"),
                "MessageEntityPre": ("<pre>", "</pre>"),
                "MessageEntityBlockquote": ("<blockquote>", "</blockquote>"),
            }
            events = {}
            entities = getattr(message, "entities", None) or []
            for entity in entities:
                offset = int(getattr(entity, "offset", 0))
                length = int(getattr(entity, "length", 0))
                left = max(offset, prefix_units)
                right = min(offset + length, prefix_units + body_units)
                if right <= left:
                    continue

                begin = utf16_to_index(body, left - prefix_units)
                finish = utf16_to_index(body, right - prefix_units)
                if finish <= begin:
                    continue

                kind = type(entity).__name__
                if kind == "MessageEntityCustomEmoji":
                    # Telethon/Heroku versions may expose the custom emoji ID
                    # under different attribute names.
                    emoji_id = getattr(entity, "document_id", None)
                    if emoji_id is None:
                        emoji_id = getattr(entity, "custom_emoji_id", None)
                    if emoji_id is None:
                        continue
                    opening, closing = (
                        f'<tg-emoji emoji-id="{int(emoji_id)}">',
                        "</tg-emoji>",
                    )
                elif kind == "MessageEntityTextUrl":
                    url = html.escape(str(getattr(entity, "url", "")), quote=True)
                    opening, closing = f'<a href="{url}">', "</a>"
                elif kind == "MessageEntityUrl":
                    selected = body[begin:finish]
                    safe_url = html.escape(selected, quote=True)
                    opening, closing = f'<a href="{safe_url}">', "</a>"
                elif kind == "MessageEntityEmail":
                    selected = body[begin:finish]
                    safe_url = html.escape("mailto:" + selected, quote=True)
                    opening, closing = f'<a href="{safe_url}">', "</a>"
                elif kind in wrappers:
                    opening, closing = wrappers[kind]
                else:
                    continue

                # Longer spans open first (outer formatting); shorter spans close first.
                events.setdefault(begin, []).append((1, -(finish - begin), opening))
                events.setdefault(finish, []).append((0, finish - begin, closing))

            # If the user pasted Telegram HTML literally (rather than sending
            # formatted text/custom emoji), keep supported tags intact. Escape all
            # other text so arbitrary HTML cannot be injected into the reply.
            allowed_tag = re.compile(
                r'</?(?:b|strong|i|em|u|s|strike|del|code|pre|blockquote|tg-spoiler)\\s*>'
                r'|<tg-emoji\\s+emoji-id=["\\']\\d+["\\']\\s*>'
                r'|<a\\s+href=["\\'][^"\\']+["\\']\\s*>',
                re.IGNORECASE,
            )

            if re.search(r'<\\s*(?:tg-emoji|pre|code|b|i|u|s|blockquote|a)\\b', body, re.IGNORECASE):
                pieces = []
                cursor = 0
                for tag_match in allowed_tag.finditer(body):
                    pieces.append(html.escape(body[cursor:tag_match.start()]))
                    pieces.append(tag_match.group(0))
                    cursor = tag_match.end()
                pieces.append(html.escape(body[cursor:]))
                converted = "".join(pieces).strip()
            else:
                pieces = []
                for index in range(len(body) + 1):
                    if index in events:
                        for _, _, tag in sorted(events[index], key=lambda item: (item[0], item[1])):
                            pieces.append(tag)
                    if index < len(body):
                        pieces.append(html.escape(body[index]))
                converted = "".join(pieces).strip()
            if not converted:
                await self._reply(message, "Не нашёл текста после команды.")
                return

            await self._reply(
                message,
                "<b>HTML-код:</b>\\n<pre>"
                + html.escape(converted[:12000])
                + "</pre>",
            )
        except Exception as exc:
            logger.exception("Could not convert message entities to HTML")
            await self._reply(
                message,
                "❌ Не удалось преобразовать сообщение: <code>"
                + html.escape(str(exc)[:200]) + "</code>",
            )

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
