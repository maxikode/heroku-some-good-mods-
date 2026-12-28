# © Heroku AI Agent
"""AI assistant for Heroku Userbot.

Supported providers use OpenAI-compatible chat-completions APIs.
Account actions are deliberately allow-listed and confirmation-gated.
"""

import html
import json
import logging
import time

import aiohttp
from herokutl.tl.custom import Message
from telethon.tl.functions.channels import CreateChannelRequest
from .. import loader, utils

logger = logging.getLogger(__name__)
PENDING_TTL = 300
MEMORY_TURNS = 8

PROVIDERS = {
    "1": {
        "name": "OpenRouter",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "models": {
            "1": ("GPT-4.1 mini", "openai/gpt-4.1-mini"),
            "2": ("Gemini 2.5 Flash", "google/gemini-2.5-flash"),
            "3": ("DeepSeek Chat", "deepseek/deepseek-chat"),
            "4": ("Llama 4 Maverick", "meta-llama/llama-4-maverick"),
            "5": ("Claude Sonnet 4", "anthropic/claude-sonnet-4"),
        },
    },
    "2": {
        "name": "OpenAI",
        "url": "https://api.openai.com/v1/chat/completions",
        "models": {
            "1": ("GPT-4.1 mini", "gpt-4.1-mini"),
            "2": ("GPT-4.1 nano", "gpt-4.1-nano"),
            "3": ("GPT-4o mini", "gpt-4o-mini"),
        },
    },
    "3": {
        "name": "Google Gemini",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "models": {
            "1": ("Gemini 2.5 Flash", "gemini-2.5-flash"),
            "2": ("Gemini 2.5 Pro", "gemini-2.5-pro"),
        },
    },
    "4": {
        "name": "Groq",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "models": {
            "1": ("Llama 3.3 70B", "llama-3.3-70b-versatile"),
            "2": ("GPT OSS 20B", "openai/gpt-oss-20b"),
        },
    },
    "5": {
        "name": "DeepSeek",
        "url": "https://api.deepseek.com/chat/completions",
        "models": {
            "1": ("DeepSeek Chat", "deepseek-chat"),
            "2": ("DeepSeek Reasoner", "deepseek-reasoner"),
        },
    },
}


@loader.tds
class AIAgentMod(loader.Module):
    """AI chat with bounded, explicit Telegram account actions."""

    strings = {"name": "AIAgent"}

    # Heroku discovers commands by introspecting every callable attribute,
    # including inherited methods. Keep registration explicit so an inherited
    # or framework-added method can never accidentally register as ".info".
    @property
    def heroku_commands(self):
        return {
            name: getattr(self, name)
            for name in ("provider", "key", "moduls", "memory", "agentinfo", "ai")
        }

    @property
    def commands(self):
        return self.heroku_commands

    async def _reply(self, message: Message, text: str):
        """Render a Rich Message card and replace the command message where possible."""
        rich = (
            '<b>🤖 HEROKU AI AGENT</b><br>'
            '<i>━━━━━━━━━━━━━━━━━━</i><br>'
            + text.replace("\\n", "<br>")
            + '<br><i>━━━━━━━━━━━━━━━━━━</i>'
        )
        try:
            return await utils.answer(
                message,
                response="Heroku AI Agent",
                rich_message=rich,
                reply_to=getattr(message, "reply_to_msg_id", None),
                silent=True,
            )
        except Exception:
            logger.warning("Rich Message rendering failed; using regular message", exc_info=True)
            try:
                return await utils.answer(message, text)
            except Exception:
                logger.exception("Could not render AI Agent response")
                return None

    def _provider_key(self):
        return self.get("provider", "1")

    def _provider(self):
        return PROVIDERS.get(self._provider_key(), PROVIDERS["1"])

    def _model(self):
        provider = self._provider()
        return self.get("model", next(iter(provider["models"].values()))[1])

    def _api_key(self):
        try:
            keys = json.loads(self.get("api_keys", "{}") or "{}")
        except (TypeError, json.JSONDecodeError):
            keys = {}
        return keys.get(self._provider_key())

    def _save_api_key(self, key):
        try:
            keys = json.loads(self.get("api_keys", "{}") or "{}")
        except (TypeError, json.JSONDecodeError):
            keys = {}
        keys[self._provider_key()] = key
        self.set("api_keys", json.dumps(keys))

    def _history(self):
        try:
            history = json.loads(self.get("chat_history", "[]") or "[]")
            return history if isinstance(history, list) else []
        except (TypeError, json.JSONDecodeError):
            return []

    def _save_history(self, history):
        self.set("chat_history", json.dumps(history[-MEMORY_TURNS * 2:], ensure_ascii=False))

    async def _ask(self, prompt):
        key = self._api_key()
        if not key:
            raise RuntimeError(
                "Для выбранного провайдера нет ключа. Используй .key [API_KEY]."
            )
        provider = self._provider()
        system = (
            "Ты помощник Telegram userbot. Отвечай по-русски. "
            "Учитывай историю диалога. Верни один JSON-объект. "
            '{"action":"answer","text":"ответ"} — обычный ответ. '
            'Если пользователь явно просит создать Telegram-канал, верни '
            '{"action":"create_channel","title":"название","about":"описание"}. '
            "Не утверждай, что действие уже выполнено. Другие действия не поддерживаются. "
            "Не запрашивай пароли, коды входа или секретные ключи."
        )
        messages = [{"role": "system", "content": system}]
        messages.extend(self._history())
        messages.append({"role": "user", "content": prompt[:6000]})
        payload = {
            "model": self._model(),
            "temperature": 0.3,
            "messages": messages,
        }
        headers = {
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "X-Title": "Heroku AI Agent",
        }
        if self._provider_key() == "1":
            headers["HTTP-Referer"] = "https://github.com/maxikode/heroku-some-good-mods-"
        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(provider["url"], headers=headers, json=payload) as response:
                body = await response.text()
                if response.status >= 400:
                    raise RuntimeError(f"{provider['name']} HTTP {response.status}: {body[:350]}")
                data = json.loads(body)
        try:
            answer = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Пустой или некорректный ответ модели.") from exc
        return answer

    def _parse(self, raw):
        raw = (raw or "").strip()
        if raw.startswith("```"):
            raw = raw.strip("`").strip()
            if raw.lower().startswith("json"):
                raw = raw[4:].strip()
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            return {"action": "answer", "text": raw[:3500]}
        try:
            obj = json.loads(raw[start:end + 1])
            return obj if isinstance(obj, dict) else {"action": "answer", "text": raw[:3500]}
        except json.JSONDecodeError:
            return {"action": "answer", "text": raw[:3500]}

    @loader.command()
    async def provider(self, message: Message):
        """[number] | Select API provider."""
        choice = utils.get_args_raw(message).strip()
        if not choice:
            rows = ["🌐 <b>Провайдеры</b>"]
            for number, item in PROVIDERS.items():
                mark = " ✓" if number == self._provider_key() else ""
                rows.append(f"<code>{number}</code>. {html.escape(item['name'])}{mark}")
            rows.append("Выбрать: <code>.provider 1</code>")
            await self._reply(message, "\n".join(rows))
            return
        if choice not in PROVIDERS:
            await self._reply(message, "Нет такого провайдера. Используй <code>.provider</code>.")
            return
        self.set("provider", choice)
        first_model = next(iter(PROVIDERS[choice]["models"].values()))[1]
        self.set("model", first_model)
        await self._reply(
            message,
            f"✅ Провайдер: <b>{html.escape(PROVIDERS[choice]['name'])}</b>. "
            "Теперь добавь ключ этого провайдера командой <code>.key [API_KEY]</code>."
        )

    @loader.command()
    async def key(self, message: Message):
        """[API_KEY] | Save key for currently selected provider."""
        key = utils.get_args_raw(message).strip()
        if not key:
            await self._reply(
                message,
                "Использование: <code>.key [API_KEY]</code>\n"
                f"Текущий провайдер: <b>{html.escape(self._provider()['name'])}</b>."
            )
            return
        if len(key) < 12 or any(c.isspace() for c in key):
            await self._reply(message, "❌ Некорректный формат ключа.")
            return
        self._save_api_key(key)
        try:
            await message.edit("🔐 API-ключ сохранён для выбранного провайдера. Значение скрыто.")
        except Exception:
            await self._reply(message, "Ключ сохранён. Удали исходное сообщение с ключом вручную.")

    @loader.command()
    async def moduls(self, message: Message):
        """Show or select a model for the current provider."""
        provider = self._provider()
        models = provider["models"]
        choice = utils.get_args_raw(message).strip()
        if not choice:
            rows = [f"🧠 <b>Модели — {html.escape(provider['name'])}</b>"]
            for number, (name, model_id) in models.items():
                mark = " ✓" if self._model() == model_id else ""
                rows.append(f"<code>{number}</code>. {html.escape(name)} — "
                            f"<code>{html.escape(model_id)}</code>{mark}")
            rows.append("Выбор: <code>.moduls 1</code>")
            await self._reply(message, "\n".join(rows))
            return
        if choice not in models:
            await self._reply(message, "Нет такой модели для выбранного провайдера.")
            return
        name, model_id = models[choice]
        self.set("model", model_id)
        await self._reply(message, f"✅ Выбрана модель <b>{html.escape(name)}</b>.")

    @loader.command()
    async def memory(self, message: Message):
        """[on|off|clear] | Control conversation memory."""
        arg = utils.get_args_raw(message).strip().lower()
        enabled = self.get("memory_enabled", True)
        if arg == "on":
            self.set("memory_enabled", True)
            await self._reply(message, "🧠 Память диалога включена.")
        elif arg == "off":
            self.set("memory_enabled", False)
            await self._reply(message, "Память отключена. Новые диалоги не будут сохраняться.")
        elif arg == "clear":
            self._save_history([])
            await self._reply(message, "🧹 История диалога очищена.")
        else:
            count = len(self._history()) // 2
            await self._reply(
                message,
                f"🧠 Память: {'включена' if enabled else 'выключена'}; "
                f"сохранено пар сообщений: {count}.\n"
                "Команды: <code>.memory on</code>, <code>.memory off</code>, "
                "<code>.memory clear</code>."
            )

    @loader.command()
    async def agentinfo(self, message: Message):
        """Show agent settings without exposing API keys."""
        provider = self._provider()
        model = self._model()
        name = next((n for n, mid in provider["models"].values() if mid == model), "Custom model")
        await self._reply(
            message,
            "🤖 <b>Heroku AI Agent</b>\n"
            f"Провайдер: <b>{html.escape(provider['name'])}</b>\n"
            f"Модель: <b>{html.escape(name)}</b>\n"
            f"Model ID: <code>{html.escape(model)}</code>\n"
            f"API-ключ: {'подключён' if self._api_key() else 'не подключён'}\n"
            f"Память: {'включена' if self.get('memory_enabled', True) else 'выключена'}\n"
            "Действия аккаунта: только поддерживаемые операции с подтверждением.\n"
            "Секретные ключи не отображаются."
        )

    def _is_owner_inline_call(self, call):
        """Return True only when the callback was pressed by this userbot owner."""
        clicker_id = getattr(getattr(call, "from_user", None), "id", None)
        owner_id = getattr(self, "_tg_id", None)
        try:
            return clicker_id is not None and owner_id is not None and int(clicker_id) == int(owner_id)
        except (TypeError, ValueError):
            return False

    async def _reject_foreign_click(self, call):
        """Show Telegram's one-button alert to anyone except the owner."""
        await call.answer("Это не ваша кнопка", show_alert=True)

    async def confirm_action(self, call):
        """Inline callback: confirm only when the owner presses the button."""
        if not self._is_owner_inline_call(call):
            await self._reject_foreign_click(call)
            return
        await call.answer()
        saved = self.get("pending_action")
        if not saved:
            await call.edit(text="Это действие уже обработано или больше не доступно.")
            return
        try:
            pending = json.loads(saved)
            if time.time() - float(pending.get("time", 0)) > PENDING_TTL:
                self.set("pending_action", None)
                await call.edit(text="⌛ Время подтверждения истекло. Отправь запрос заново.")
                return
            if pending.get("action") != "create_channel":
                self.set("pending_action", None)
                await call.edit(text="❌ Этот тип действия не поддерживается.")
                return
            title = str(pending.get("title", "")).strip()[:128]
            about = str(pending.get("about", "")).strip()[:255]
            if not title:
                self.set("pending_action", None)
                await call.edit(text="❌ Не задано название канала.")
                return
            # Clear first to prevent duplicate execution from repeated button taps.
            self.set("pending_action", None)
            result = await self._client(CreateChannelRequest(
                title=title, about=about, broadcast=True, megagroup=False
            ))
            chat = result.chats[0] if result.chats else None
            actual_title = getattr(chat, "title", title)
            await call.edit(
                text="✅ Канал создан.\\nНазвание: <b>" +
                html.escape(actual_title) + "</b>\\nОписание: " +
                html.escape(about or "не задано")
            )
        except Exception as exc:
            logger.exception("Inline-confirmed action failed")
            self.set("pending_action", None)
            await call.edit(
                text="❌ Не удалось выполнить действие: <code>" +
                html.escape(str(exc)[:300]) + "</code>"
            )

    async def cancel_action(self, call):
        """Inline callback: cancel only when the owner presses the button."""
        if not self._is_owner_inline_call(call):
            await self._reject_foreign_click(call)
            return
        await call.answer()
        self.set("pending_action", None)
        await call.edit(text="Действие отменено.")

    async def _show_confirmation(self, status, title, about):
        text = (
            "⚠️ <b>Подтверди создание Telegram-канала</b>\\n"
            "Название: <b>" + html.escape(title) + "</b>\\n"
            "Описание: " + html.escape(about or "не задано") +
            "\\n\\nПроверь данные и нажми одну из кнопок."
        )
        markup = [[
            {"text": "✅ Подтвердить", "callback": self.confirm_action},
            {"text": "❌ Отмена", "callback": self.cancel_action},
        ]]
        try:
            await self.inline.form(
                text=text,
                message=status,
                reply_markup=markup,
                # Let callbacks reach our handler so non-owners receive the
                # requested "Это не ваша кнопка" alert instead of a generic denial.
                manual_security=True,
                force_me=False,
            )
        except Exception:
            logger.exception("Could not display inline confirmation form")
            await status.edit(
                text + "\\nЕсли кнопки недоступны, используй "
                "<code>.ai подтвердить</code> или <code>.ai отмена</code>."
            )

    @loader.command()
    async def ai(self, message: Message):
        """[prompt|подтвердить|отмена] | Ask AI or confirm channel creation."""
        prompt = utils.get_args_raw(message).strip()
        if not prompt:
            await self._reply(message, "Напиши запрос: <code>.ai объясни, что такое API</code>")
            return
        command = prompt.casefold()
        if command in ("отмена", "отменить", "нет"):
            self.set("pending_action", None)
            await self._reply(message, "Действие отменено.")
            return
        if command in ("подтвердить", "да"):
            saved = self.get("pending_action")
            if not saved:
                await self._reply(message, "Нет ожидающего подтверждения действия.")
                return
            try:
                pending = json.loads(saved)
                if time.time() - float(pending.get("time", 0)) > PENDING_TTL:
                    raise ValueError("Срок подтверждения истёк.")
                if pending.get("action") != "create_channel":
                    raise ValueError("Неподдерживаемое действие.")
                title = str(pending.get("title", "")).strip()[:128]
                about = str(pending.get("about", "")).strip()[:255]
                if not title:
                    raise ValueError("Не задано название канала.")
                result = await self._client(CreateChannelRequest(
                    title=title, about=about, broadcast=True, megagroup=False
                ))
                self.set("pending_action", None)
                chat = result.chats[0] if result.chats else None
                actual_title = getattr(chat, "title", title)
                await self._reply(
                    message,
                    "✅ Канал создан.\nНазвание: <b>" + html.escape(actual_title) +
                    "</b>\nОписание: " + html.escape(about or "не задано")
                )
            except Exception as exc:
                self.set("pending_action", None)
                await self._reply(
                    message,
                    "❌ Не удалось создать канал: <code>" +
                    html.escape(str(exc)[:300]) + "</code>"
                )
            return

        if not self._api_key():
            await self._reply(
                message,
                "Сначала выбери провайдера <code>.provider</code> и добавь его ключ через <code>.key [API_KEY]</code>."
            )
            return
        status = await self._reply(message, "🤖 Обрабатываю запрос…")
        try:
            raw = await self._ask(prompt)
            plan = self._parse(raw)
            answer = str(plan.get("text", raw)).strip()[:3500]
            if self.get("memory_enabled", True):
                history = self._history()
                history.extend([
                    {"role": "user", "content": prompt[:6000]},
                    {"role": "assistant", "content": answer or "Запрос подготовлен."},
                ])
                self._save_history(history)
            if plan.get("action") == "create_channel":
                title = str(plan.get("title", "")).strip()[:128]
                about = str(plan.get("about", "")).strip()[:255]
                if not title:
                    await status.edit("Не удалось определить название канала. Уточни запрос.")
                    return
                self.set("pending_action", json.dumps({
                    "action": "create_channel", "title": title,
                    "about": about, "time": time.time()
                }, ensure_ascii=False))
                await self._show_confirmation(status, title, about)
            else:
                await status.edit(html.escape(answer) if answer else "Модель не вернула ответ.")
        except Exception as exc:
            logger.warning("AI request failed: %s", str(exc)[:250])
            await status.edit("❌ Ошибка ИИ: <code>" + html.escape(str(exc)[:350]) + "</code>")
