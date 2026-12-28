# © Heroku AI Agent
"""AI assistant for Heroku Userbot. Account actions are confirmation-gated."""

import html
import json
import logging
import time

import aiohttp
from herokutl.tl.custom import Message
from telethon.tl.functions.channels import CreateChannelRequest
from .. import loader, utils

logger = logging.getLogger(__name__)
API_URL = "https://openrouter.ai/api/v1/chat/completions"
PENDING_TTL = 300
MODELS = {
    "1": ("GPT-4.1 mini", "openai/gpt-4.1-mini"),
    "2": ("Gemini 2.5 Flash", "google/gemini-2.5-flash"),
    "3": ("DeepSeek Chat", "deepseek/deepseek-chat"),
    "4": ("Llama 4 Maverick", "meta-llama/llama-4-maverick"),
    "5": ("Claude Sonnet 4", "anthropic/claude-sonnet-4"),
}


@loader.tds
class AIAgentMod(loader.Module):
    """AI chat with a limited set of safe Telegram actions."""

    strings = {"name": "AIAgent"}

    async def _reply(self, message: Message, text: str):
        try:
            return await message.respond(text, parse_mode="html", link_preview=False)
        except Exception:
            logger.warning("HTML reply failed", exc_info=True)
            return await message.respond(text, parse_mode=None, link_preview=False)

    def _model(self):
        return self.get("model", MODELS["1"][1])

    async def _ask(self, prompt):
        key = self.get("api_key")
        if not key:
            raise RuntimeError("Сначала подключи ключ через .key [API_KEY].")
        system = (
            "Ты помощник Telegram userbot. Отвечай по-русски. Верни один JSON-объект. "
            'Обычный ответ: {"action":"answer","text":"ответ"}. '
            'Только если пользователь явно просит создать Telegram-канал: '
            '{"action":"create_channel","title":"название","about":"описание"}. '
            "Не заявляй, что действие уже выполнено. Другие действия не поддерживаются."
        )
        payload = {"model": self._model(), "temperature": 0.3, "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt[:6000]},
        ]}
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                   "HTTP-Referer": "https://github.com/maxikode/heroku-some-good-mods-",
                   "X-Title": "Heroku AI Agent"}
        timeout = aiohttp.ClientTimeout(total=45)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(API_URL, headers=headers, json=payload) as response:
                body = await response.text()
                if response.status >= 400:
                    raise RuntimeError(f"OpenRouter HTTP {response.status}: {body[:350]}")
                data = json.loads(body)
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("Пустой или некорректный ответ модели.") from exc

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
    async def key(self, message: Message):
        """[API_KEY] | Save OpenRouter key."""
        key = utils.get_args_raw(message).strip()
        if not key:
            await self._reply(message, "Использование: <code>.key [OpenRouter API_KEY]</code>")
            return
        if len(key) < 12 or any(c.isspace() for c in key):
            await self._reply(message, "❌ Некорректный формат ключа.")
            return
        self.set("api_key", key)
        try:
            await message.edit("🔐 API-ключ сохранён. Его значение не отображается.")
        except Exception:
            await self._reply(message, "Ключ сохранён. Удали исходное сообщение с ключом вручную.")

    @loader.command()
    async def moduls(self, message: Message):
        """Show or choose an AI model: .moduls [1-5]."""
        choice = utils.get_args_raw(message).strip()
        if not choice:
            rows = ["🧠 <b>Модели</b>"]
            for number, (name, model_id) in MODELS.items():
                mark = " ✓" if self._model() == model_id else ""
                rows.append(f"<code>{number}</code>. {html.escape(name)} — "
                            f"<code>{html.escape(model_id)}</code>{mark}")
            rows.append("Выбор: <code>.moduls 1</code>")
            await self._reply(message, "\n".join(rows))
            return
        if choice not in MODELS:
            await self._reply(message, "Нет такой модели. Напиши <code>.moduls</code>.")
            return
        name, model_id = MODELS[choice]
        self.set("model", model_id)
        await self._reply(message, f"✅ Выбрана <b>{html.escape(name)}</b>.")

    @loader.command()
    async def info(self, message: Message):
        """Show agent settings without exposing secrets."""
        model = self._model()
        name = next((n for n, mid in MODELS.values() if mid == model), "Custom model")
        await self._reply(message,
            "🤖 <b>Heroku AI Agent</b>\n"
            f"Модель: <b>{html.escape(name)}</b>\n"
            f"Model ID: <code>{html.escape(model)}</code>\n"
            "API: OpenRouter\n"
            f"Ключ: {'подключён' if self.get('api_key') else 'не подключён'}\n"
            "Функции: ответы на вопросы; подготовка создания канала с подтверждением.\n"
            "API-ключ не показывается.")

    @loader.command()
    async def ai(self, message: Message):
        """[prompt|подтвердить|отмена] | Ask AI or confirm pending channel creation."""
        prompt = utils.get_args_raw(message).strip()
        if not prompt:
            await self._reply(message, "Напиши запрос: <code>.ai объясни, что такое API</code>")
            return
        cmd = prompt.casefold()
        if cmd in ("отмена", "отменить", "нет"):
            self.set("pending_action", None)
            await self._reply(message, "Действие отменено.")
            return
        if cmd in ("подтвердить", "да"):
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
                await self._reply(message,
                    "✅ Канал создан.\nНазвание: <b>" + html.escape(actual_title) +
                    "</b>\nОписание: " + html.escape(about or "не задано"))
            except Exception as exc:
                self.set("pending_action", None)
                await self._reply(message, "❌ Не удалось создать канал: <code>" +
                                  html.escape(str(exc)[:300]) + "</code>")
            return

        if not self.get("api_key"):
            await self._reply(message, "Сначала подключи ключ: <code>.key [API_KEY]</code>")
            return
        status = await self._reply(message, "🤖 Обрабатываю запрос…")
        try:
            raw = await self._ask(prompt)
            plan = self._parse(raw)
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
                await status.edit(
                    "⚠️ <b>Подтверди создание канала</b>\n"
                    "Название: <b>" + html.escape(title) + "</b>\n"
                    "Описание: " + html.escape(about or "не задано") + "\n\n"
                    "Создать: <code>.ai подтвердить</code>\n"
                    "Отменить: <code>.ai отмена</code>\n"
                    "Подтверждение действует 5 минут."
                )
            else:
                answer = str(plan.get("text", raw)).strip()[:3500]
                await status.edit(html.escape(answer) if answer else "Модель не вернула ответ.")
        except Exception as exc:
            logger.warning("AI request failed: %s", str(exc)[:250])
            await status.edit("❌ Ошибка ИИ: <code>" + html.escape(str(exc)[:350]) + "</code>")
