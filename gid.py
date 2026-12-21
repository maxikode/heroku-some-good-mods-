# © Heroku GID Scam Check
"""Check Telegram usernames with @gidbanbot and watch newly opened private chats."""

import asyncio
import logging
import re

from herokutl.tl.custom import Message

from .. import loader, utils

logger = logging.getLogger(__name__)
BOT_USERNAME = "@gidbanbot"
REQUEST_TIMEOUT = 30
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{5,32}$")


@loader.tds
class GIDCheckMod(loader.Module):
    """Check reputation using GID bot."""

    strings = {"name": "GIDCheck"}

    async def _reply(self, message: Message, text: str):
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

    def _classify(self, text: str) -> str:
        normalized = (text or "").casefold()
        if "репутация: мошенник" in normalized or "добавлен в скам-базу" in normalized:
            return "❌ Этот человек находится в скам листе."
        if "репутация: надежный" in normalized or "репутация: надёжный" in normalized:
            return "🟢 Этот человек надёжный в скам листе."
        if "репутация: чист" in normalized:
            return "🟠 Этот человек чист в скам листе."
        return "⚪ Статус неизвестен: GID не вернул распознанный результат."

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
            return self._classify(answer)
        except asyncio.TimeoutError:
            return "⚪ Статус неизвестен: @gidbanbot не ответил за отведённое время. Проверь, что бот запущен и доступен."
        except Exception as exc:
            logger.exception("GID lookup failed for @%s", username)
            return "⚪ Не удалось получить ответ от @gidbanbot: " + str(exc)[:180]

    @loader.command()
    async def ssave(self, message: Message):
        """@username | Check username in GID scam database."""
        try:
            username = self._extract_username(utils.get_args_raw(message))
        except ValueError as exc:
            await self._reply(message, str(exc))
            return

        status = await self._reply(message, "🔎 Проверяю @" + username + " через @gidbanbot…")
        result = await self._check(username)
        if status:
            try:
                await status.edit(result, parse_mode=None)
                return
            except Exception:
                logger.debug("Could not edit GID status message", exc_info=True)
        await self._reply(message, result)

    @loader.command()
    async def ssave_on(self, message: Message):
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
    async def ssave_off(self, message: Message):
        """Disable automatic checks for new private chats."""
        self.set("ssave_enabled", False)
        await self._reply(message, "⏹ Автопроверка новых чатов выключена.")

    @loader.watcher("in", "only_pm", "no_commands")
    async def ssave_new_chat_watcher(self, message: Message):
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
                parse_mode=None,
            )
        except Exception:
            logger.exception("Automatic GID check failed for new private chat %s", chat_id)
