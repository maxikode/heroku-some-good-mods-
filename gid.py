# © Heroku GID Scam Check
"""Check Telegram usernames with @gidbanbot and watch newly opened private chats."""

import asyncio
import logging
import re

from .. import loader, utils

logger = logging.getLogger(__name__)
BOT_USERNAME = "@gidbanbot"
REQUEST_TIMEOUT = 30
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{5,32}$")


@loader.tds
class GIDCheckMod(loader.Module):
    """Check reputation using GID bot."""

    strings = {"name": "GIDCheck"}

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "scam_emoji",
                "🔴",
                "Обычный эмодзи или ID Premium-эмодзи. Для установки Premium-эмодзи ответь командой .ssave_emoji scam на сообщение с нужным эмодзи.",
                validator=loader.validators.String(),
            ),
            loader.ConfigValue(
                "clean_emoji",
                "🟠",
                "Обычный эмодзи или ID Premium-эмодзи. Для установки Premium-эмодзи ответь командой .ssave_emoji clean на сообщение с нужным эмодзи.",
                validator=loader.validators.String(),
            ),
            loader.ConfigValue(
                "trusted_emoji",
                "🟢",
                "Обычный эмодзи или ID Premium-эмодзи. Для установки Premium-эмодзи ответь командой .ssave_emoji trusted на сообщение с нужным эмодзи.",
                validator=loader.validators.String(),
            ),
        )

    def _emoji_markup(self, option: str, fallback: str) -> str:
        value = str(self.config[option] or fallback).strip()
        # A numeric custom-emoji document ID is supported by Telegram HTML.
        if value.isdigit():
            return f'<tg-emoji emoji-id="{value}">{fallback}</tg-emoji>'
        # Keep user-supplied ordinary emoji as plain Unicode text.
        return utils.escape_html(value)

    @loader.command()
    async def ssave_emoji(self, message):
        """[scam|clean|trusted] Reply to a message containing one Premium emoji to set it."""
        args = utils.get_args_raw(message).strip().lower()
        options = {
            "scam": ("scam_emoji", "🔴"),
            "clean": ("clean_emoji", "🟠"),
            "trusted": ("trusted_emoji", "🟢"),
        }
        if args not in options:
            await self._reply(
                message,
                "Использование: ответь командой .ssave_emoji scam|clean|trusted "
                "на сообщение, в котором находится нужный Premium-эмодзи.",
            )
            return

        try:
            replied = await message.get_reply_message()
        except Exception:
            replied = None
        if not replied:
            await self._reply(message, "❌ Нужно ответить этой командой на сообщение с Premium-эмодзи.")
            return

        entities = getattr(replied, "entities", None) or []
        custom = next(
            (entity for entity in entities if type(entity).__name__ == "MessageEntityCustomEmoji"),
            None,
        )
        if custom is None:
            await self._reply(message, "❌ В сообщении не найден Premium-эмодзи. Отправь эмодзи отдельным сообщением и ответь на него.")
            return

        option, fallback = options[args]
        self.config[option] = str(custom.document_id)
        await self._reply(
            message,
            "✅ Premium-эмодзи сохранён для статуса " + args
            + ": " + self._emoji_markup(option, fallback),
        )

    async def _reply(self, message, text: str):
        try:
            return await message.respond(text, parse_mode=None, link_preview=False)
        except Exception:
            logger.exception("Could not send GID check result")
            return None

    def _extract_username(self, value: str) -> str:
        value = (value or "").strip()
        match = re.search(r"@?([A-Za-z0-9_]{5,32})", value)
        if not match:
            raise ValueError("Укажи корректный Telegram username, например .ssave @username")
        username = match.group(1)
        if not USERNAME_RE.fullmatch(username):
            raise ValueError("Некорректный username.")
        return username

    def _classify(self, text: str, username: str) -> str:
        normalized = (text or "").casefold()
        person = "@" + username
        if "репутация: мошенник" in normalized or "добавлен в скам-базу" in normalized:
            emoji = self._emoji_markup("scam_emoji", "🔴")
            return emoji + " Этот человек " + person + " находится в скам листе."
        if "репутация: надежный" in normalized or "репутация: надёжный" in normalized:
            emoji = self._emoji_markup("trusted_emoji", "🟢")
            return emoji + " Этот человек " + person + " надёжный в скам листе."
        if "репутация: чист" in normalized:
            emoji = self._emoji_markup("clean_emoji", "🟠")
            return emoji + " Этот человек " + person + " чист в скам листе."
        return "⚪ Не удалось определить статус " + person + ": @gidbanbot не вернул распознанный результат."

    async def _edit_command(self, message, text: str):
        """Replace the original command message; fall back to a reply if editing is unavailable."""
        try:
            await message.edit(text, parse_mode="html", link_preview=False)
            return True
        except Exception:
            logger.debug("Could not edit original .ssave command", exc_info=True)
            await self._reply(message, text)
            return False

    async def _query_gid(self, username: str) -> str:
        """Ask GID bot and return its first response."""
        async with self._client.conversation(
            BOT_USERNAME, timeout=REQUEST_TIMEOUT
        ) as conv:
            await conv.send_message("@" + username)
            # Ignore intermediate bot prompts/status messages; wait for a reputation result.
            for _ in range(5):
                response = await conv.get_response()
                answer = getattr(response, "raw_text", None) or getattr(response, "message", "") or ""
                lowered = answer.casefold()
                if "репутация:" in lowered:
                    return answer
            return answer

    async def _check(self, username: str) -> str:
        try:
            answer = await self._query_gid(username)
            return self._classify(answer, username)
        except asyncio.TimeoutError:
            return "⚪ @" + username + ": @gidbanbot не ответил за отведённое время."
        except Exception as exc:
            logger.exception("GID lookup failed for @%s", username)
            return "⚪ @" + username + ": не удалось получить ответ от @gidbanbot: " + str(exc)[:150]

    @loader.command()
    async def ssave(self, message):
        """@username | Check username in GID scam database."""
        try:
            username = self._extract_username(utils.get_args_raw(message))
        except ValueError as exc:
            await self._edit_command(message, str(exc))
            return

        await self._edit_command(message, "🔎 Проверяю @" + username + " через @gidbanbot…")
        result = await self._check(username)
        await self._edit_command(message, result)

    @loader.command()
    async def ssave_on(self, message):
        """Enable checks for private chats that appear after activation."""
        existing = set()
        try:
            async for dialog in self._client.iter_dialogs():
                if getattr(dialog, "is_user", False):
                    existing.add(int(dialog.id))
        except Exception as exc:
            logger.exception("Could not snapshot existing private dialogs")
            await self._reply(
                message,
                "❌ Не удалось получить список существующих чатов. Автопроверка не включена: "
                + str(exc)[:160],
            )
            return

        self.set("ssave_enabled", True)
        self.set("ssave_existing_dialog_ids", sorted(existing))
        self.set("ssave_checked_dialog_ids", [])
        await self._reply(
            message,
            "✅ Автопроверка включена. Будут проверяться только новые личные чаты, "
            "которых не было в списке диалогов на момент включения.",
        )

    @loader.command()
    async def ssave_off(self, message):
        """Disable automatic checks for new private chats."""
        self.set("ssave_enabled", False)
        await self._reply(message, "⏹ Автопроверка новых чатов выключена.")

    @loader.watcher("in", "only_pm", "no_commands")
    async def ssave_new_chat_watcher(self, message):
        """Check the sender only when a previously unseen private dialog appears."""
        if not self.get("ssave_enabled", False):
            return
        if getattr(message, "out", False):
            return

        chat_id = getattr(message, "chat_id", None) or getattr(message, "peer_id", None)
        if chat_id is None:
            return
        try:
            chat_id = int(chat_id.user_id if hasattr(chat_id, "user_id") else chat_id)
        except (TypeError, ValueError):
            return

        existing = set(self.get("ssave_existing_dialog_ids", []) or [])
        checked = set(self.get("ssave_checked_dialog_ids", []) or [])
        if chat_id in existing or chat_id in checked:
            return

        # Mark immediately to prevent duplicate lookups from subsequent messages.
        checked.add(chat_id)
        self.set("ssave_checked_dialog_ids", sorted(checked))

        try:
            sender = await message.get_sender()
            username = getattr(sender, "username", None)
            if not username:
                await self._client.send_message(
                    "me",
                    "⚪ Новый личный чат обнаружен, но у отправителя нет username — "
                    "автоматически проверить его через @gidbanbot нельзя.",
                )
                return

            result = await self._check(username)
            display = "@" + username
            await self._client.send_message(
                "me",
                "🔎 Проверка нового личного чата: " + display + "\n" + result,
                parse_mode="html",
            )
        except Exception:
            logger.exception("Automatic GID check failed for new private chat %s", chat_id)
