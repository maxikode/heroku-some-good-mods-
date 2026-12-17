# © Heroku Your Profile
# Compatible with Heroku Userbot / Hikka-style loader (AGPLv3)

import html
import io
import logging
import re
from pathlib import Path

from herokutl.tl.custom import Message

from .. import loader, main, utils

logger = logging.getLogger(__name__)

MAX_PROFILE_MEDIA_SIZE = 20 * 1024 * 1024


def _inline_format(value):
    """Convert a small, safe Markdown subset to Telegram HTML."""
    value = html.escape(value, quote=False)
    value = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", value)
    value = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"<i>\1</i>", value)
    value = re.sub(r"`([^`\n]+?)`", r"<code>\1</code>", value)
    return value


def _render_table(rows):
    """Render a Markdown table as a compact monospace grid."""
    cells = []
    for row in rows:
        parts = [part.strip() for part in row.strip().strip("|").split("|")]
        if parts and all(re.fullmatch(r":?-{3,}:?", part) for part in parts):
            continue
        cells.append(parts)

    if not cells:
        return ""

    columns = max(len(row) for row in cells)
    widths = [3] * columns
    for row in cells:
        for index, cell in enumerate(row):
            widths[index] = min(24, max(widths[index], len(cell)))

    def fit(value, width):
        value = value[:width]
        return value + (" " * max(0, width - len(value)))

    top = "┌" + "┬".join("─" * (width + 2) for width in widths) + "┐"
    middle = "├" + "┼".join("─" * (width + 2) for width in widths) + "┤"
    bottom = "└" + "┴".join("─" * (width + 2) for width in widths) + "┘"
    output = [top]
    for index, row in enumerate(cells):
        row = row + [""] * (columns - len(row))
        output.append("│ " + " │ ".join(fit(cell, widths[i]) for i, cell in enumerate(row)) + " │")
        output.append(bottom if index == len(cells) - 1 else middle)
    return "<pre>" + html.escape("\n".join(output)) + "</pre>"


def _render_profile(source):
    """Support headings, paragraphs, bullet/numbered lists, quotes and tables."""
    lines = (source or "").splitlines()
    output = []
    index = 0

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()

        if not stripped:
            output.append("")
            index += 1
            continue

        # Markdown table: | cell | cell |, optionally followed by |---|---|.
        if stripped.startswith("|") and "|" in stripped[1:]:
            table_rows = []
            while index < len(lines) and lines[index].strip().startswith("|") and "|" in lines[index].strip()[1:]:
                table_rows.append(lines[index].strip())
                index += 1
            output.append(_render_table(table_rows))
            continue

        if stripped == "---" or stripped == "***":
            output.append("──────────────")
        elif stripped.startswith("### "):
            output.append("<b>" + _inline_format(stripped[4:]) + "</b>")
        elif stripped.startswith("## "):
            output.append("<b>" + _inline_format(stripped[3:]) + "</b>")
        elif stripped.startswith("# "):
            output.append("<b>" + _inline_format(stripped[2:]) + "</b>")
        elif re.match(r"^[-*+]\s+", stripped):
            output.append("• " + _inline_format(re.sub(r"^[-*+]\s+", "", stripped)))
        elif re.match(r"^\d+[.)]\s+", stripped):
            output.append(_inline_format(stripped))
        elif stripped.startswith("> "):
            output.append("│ " + _inline_format(stripped[2:]))
        else:
            output.append(_inline_format(line))
        index += 1

    rendered = "\n".join(output).strip()
    return rendered or html.escape(source or "")


@loader.tds
class YourProfileMod(loader.Module):
    """Create, display and delete your personal profile."""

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
        """[text] | Save profile blocks. Reply to a photo/video to attach it."""
        text = utils.get_args_raw(message)
        reply = await message.get_reply_message()
        media_message = reply if reply and reply.media else (
            message if getattr(message, "media", None) else None
        )

        if not text and not media_message:
            await utils.answer(
                message,
                "Укажи текст профиля или ответь командой на фото/видео.\n"
                "Можно использовать заголовки (#), таблицы Markdown, списки (-), "
                "цитаты (>), разделители (---) и обычные абзацы.\n"
                "Пример: <code>.setprofile # Мой профиль</code>",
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

                if not re.fullmatch(r"\.[a-z0-9]{2,5}", ext):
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

    @loader.command()
    async def profile(self, message: Message):
        """Send your saved profile with formatted blocks."""
        text = self.get("profile_text", "") or ""
        rendered = _render_profile(text) if text else ""
        media_path = self.get("media_path")

        if not text and not media_path:
            await utils.answer(message, "У тебя ещё нет профиля. Создай его командой <code>.setprofile</code>.")
            return

        try:
            if media_path:
                path = Path(media_path)
                if not path.is_file():
                    self.set("media_path", None)
                    self.set("media_name", None)
                    if rendered:
                        await self._client.send_message(
                            message.peer_id, rendered, parse_mode="html", reply_to=message.id
                        )
                    else:
                        await utils.answer(message, "Файл профиля не найден. Создай профиль заново.")
                    return

                with path.open("rb") as file_obj:
                    media = io.BytesIO(file_obj.read())
                media.name = self.get("media_name") or path.name

                # Telegram media captions have a shorter limit; keep rich text as a
                # separate message so tables and other blocks are not cut off.
                await self._client.send_file(
                    message.peer_id,
                    media,
                    reply_to=message.id,
                )
                if rendered:
                    await self._client.send_message(
                        message.peer_id, rendered, parse_mode="html"
                    )
                if message.out:
                    await message.delete()
            else:
                await self._client.send_message(
                    message.peer_id, rendered, parse_mode="html", reply_to=message.id
                )
                if message.out:
                    await message.delete()
        except Exception:
            logger.exception("Failed to send saved profile")
            await utils.answer(message, "Не удалось отправить профиль. Подробности есть в журнале Heroku.")

    @loader.command()
    async def delprofile(self, message: Message):
        """Delete your saved profile."""
        self._remove_saved_media()
        self.set("profile_text", None)
        await utils.answer(message, "🗑 Профиль удалён.")
