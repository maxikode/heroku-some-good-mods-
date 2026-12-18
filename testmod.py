# © Heroku Your Profile
# Remote static scanner for third-party Python modules.
# Fetches source into memory only; never installs or executes inspected code.

import ast
import hashlib
import ipaddress
import logging
import socket
from urllib.parse import urlparse

import requests
from herokutl.tl.custom import Message

from .. import loader, utils

logger = logging.getLogger(__name__)
MAX_SOURCE_BYTES = 1_000_000

DANGEROUS_CALLS = {
    "eval": ("HIGH", "Dynamic code evaluation"),
    "exec": ("HIGH", "Dynamic code execution"),
    "compile": ("MEDIUM", "Runtime code compilation"),
    "__import__": ("MEDIUM", "Dynamic import"),
    "system": ("HIGH", "Shell command execution"),
    "popen": ("HIGH", "Shell or process execution"),
    "Popen": ("HIGH", "Process creation"),
    "run": ("MEDIUM", "Subprocess execution; inspect arguments"),
    "check_call": ("MEDIUM", "Subprocess execution; inspect arguments"),
    "check_output": ("MEDIUM", "Subprocess execution; inspect arguments"),
}
SENSITIVE_MODULES = {
    "subprocess": ("HIGH", "Process execution capability"),
    "ctypes": ("HIGH", "Native memory/library access"),
    "pty": ("HIGH", "Pseudo-terminal access"),
    "pickle": ("HIGH", "Unsafe object deserialization capability"),
    "marshal": ("HIGH", "Low-level deserialization capability"),
    "socket": ("MEDIUM", "Direct network access"),
    "requests": ("MEDIUM", "Outbound network requests"),
    "urllib": ("MEDIUM", "Outbound network requests"),
    "aiohttp": ("MEDIUM", "Outbound network requests"),
    "httpx": ("MEDIUM", "Outbound network requests"),
    "importlib": ("MEDIUM", "Dynamic module loading"),
}


class StaticModuleScanner(ast.NodeVisitor):
    def __init__(self):
        self.findings = []
        self.seen = set()
        self.aliases = {}

    def add(self, severity, code, description, node):
        line = getattr(node, "lineno", 1)
        key = (code, line)
        if key not in self.seen:
            self.seen.add(key)
            self.findings.append((severity, code, description, line))

    def visit_Import(self, node):
        for item in node.names:
            root = item.name.split(".", 1)[0]
            self.aliases[item.asname or root] = root
            if root in SENSITIVE_MODULES:
                severity, description = SENSITIVE_MODULES[root]
                self.add(severity, "SENSITIVE_IMPORT",
                         f"Import {item.name}: {description}", node)
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        root = (node.module or "").split(".", 1)[0]
        if root in SENSITIVE_MODULES:
            severity, description = SENSITIVE_MODULES[root]
            self.add(severity, "SENSITIVE_IMPORT",
                     f"Import from {node.module}: {description}", node)
        for item in node.names:
            if item.name in {"exec", "eval", "system", "popen", "loads"}:
                self.add("HIGH", "SENSITIVE_SYMBOL",
                         f"Imported sensitive symbol {item.name}", node)
        self.generic_visit(node)

    def dotted_name(self, node):
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            parent = self.dotted_name(node.value)
            return f"{parent}.{node.attr}" if parent else node.attr
        return ""

    def visit_Call(self, node):
        name = self.dotted_name(node.func)
        leaf = name.rsplit(".", 1)[-1]
        if leaf in DANGEROUS_CALLS:
            severity, description = DANGEROUS_CALLS[leaf]
            self.add(severity, "SUSPICIOUS_CALL",
                     f"{name}: {description}", node)
        if name.endswith((".send_message", ".send_file", ".delete_messages")):
            self.add("MEDIUM", "TELEGRAM_ACTION",
                     "Telegram account action; verify intent and permissions", node)
        self.generic_visit(node)


def scan_source(source, filename):
    raw = source.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > MAX_SOURCE_BYTES:
        return digest, "BLOCKED", [
            ("HIGH", "SOURCE_TOO_LARGE",
             "Source exceeds the 1 MB limit", 1)
        ]
    try:
        tree = ast.parse(source, filename=filename)
    except (SyntaxError, ValueError) as exc:
        return digest, "BLOCKED", [
            ("HIGH", "SYNTAX_ERROR", str(exc),
             getattr(exc, "lineno", 1) or 1)
        ]

    visitor = StaticModuleScanner()
    visitor.visit(tree)
    findings = sorted(
        visitor.findings,
        key=lambda item: ({"HIGH": 0, "MEDIUM": 1, "LOW": 2}[item[0]], item[3])
    )
    status = (
        "BLOCKED" if any(item[0] == "HIGH" for item in findings)
        else "REVIEW" if findings
        else "NO_STATIC_FLAGS"
    )
    return digest, status, findings


def _validate_public_https_url(url):
    parsed = urlparse(url)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("Некорректный порт в ссылке.")

    if (
        parsed.scheme.lower() != "https" or not parsed.hostname
        or parsed.username or parsed.password
        or port not in (None, 443)
    ):
        raise ValueError("Разрешены только публичные HTTPS-ссылки на стандартном порту.")

    try:
        addresses = socket.getaddrinfo(
            parsed.hostname, 443, 0, socket.SOCK_STREAM
        )
    except socket.gaierror:
        raise ValueError("Не удалось определить адрес сервера.")
    if not addresses:
        raise ValueError("Не удалось определить адрес сервера.")

    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if (
            not ip.is_global or ip.is_private or ip.is_loopback
            or ip.is_link_local or ip.is_reserved or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValueError("Ссылка ведёт на локальный или непубличный адрес.")
    return parsed


def fetch_source_in_memory(url):
    # Follow a small number of HTTPS redirects manually. Each destination
    # is validated before connecting, so redirects cannot target local hosts.
    current_url = url
    response = None
    headers = {"User-Agent": "Heroku-Static-Module-Scanner/1.1"}
    redirect_codes = {301, 302, 303, 307, 308}

    for _ in range(6):
        _validate_public_https_url(current_url)
        response = requests.get(
            current_url,
            timeout=(8, 15),
            allow_redirects=False,
            stream=True,
            headers=headers,
        )
        if response.status_code not in redirect_codes:
            break

        location = response.headers.get("Location")
        response.close()
        response = None
        if not location:
            raise ValueError("Сервер вернул перенаправление без адреса.")
        from urllib.parse import urljoin
        current_url = urljoin(current_url, location)
    else:
        raise ValueError("Слишком много перенаправлений (лимит — 5).")

    try:
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "").lower()
        if "text/html" in content_type:
            raise ValueError(
                "Ссылка вернула HTML-страницу, а не исходный код Python. "
                "Для GitHub используй ссылку Raw."
            )
        size = response.headers.get("Content-Length")
        if size:
            try:
                if int(size) > MAX_SOURCE_BYTES:
                    raise ValueError("Файл больше допустимого лимита 1 МБ.")
            except ValueError as exc:
                if "лимита" in str(exc):
                    raise
                # Ignore malformed Content-Length; streamed size is checked below.

        chunks = []
        total = 0
        for chunk in response.iter_content(chunk_size=16384):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_SOURCE_BYTES:
                raise ValueError("Файл больше допустимого лимита 1 МБ.")
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8-sig")
    finally:
        if response is not None:
            response.close()


@loader.tds
class TestModMod(loader.Module):
    """Check remote Python module source for suspicious patterns without installing it."""

    strings = {"name": "TestMod"}

    @loader.command()
    async def testmod(self, message: Message):
        """<url> | Check a Python module link without installing or running it."""
        url = utils.get_args_raw(message).strip()
        if not url:
            await utils.answer(
                message,
                "Укажи прямую HTTPS-ссылку на Python-файл.\n"
                "Пример: <code>.testmod https://example.com/module.py</code>",
            )
            return

        status_message = await utils.answer(
            message,
            "🔎 Проверяю исходный код…\n"
            "Он будет прочитан только в память — без установки и запуска.",
        )
        try:
            source = await utils.run_sync(fetch_source_in_memory, url)
            filename = urlparse(url).path.rsplit("/", 1)[-1] or "remote_module.py"
            digest, status, findings = scan_source(source, filename)

            labels = {
                "BLOCKED": "🔴 ВЫСОКИЙ РИСК — обнаружены опасные признаки",
                "REVIEW": "🟠 НУЖНА РУЧНАЯ ПРОВЕРКА",
                "NO_STATIC_FLAGS": "🟢 Известные подозрительные признаки не найдены",
            }
            icons = {"HIGH": "🔴", "MEDIUM": "🟠", "LOW": "🟡"}
            details = "\n".join(
                f"{icons.get(level, '⚪')} <b>{level}</b> · строка {line}: "
                f"{utils.escape_html(description)}"
                for level, _code, description, line in findings[:12]
            ) or "Срабатываний статического анализа нет."

            result = (
                f"<b>Результат проверки</b>\n"
                f"<b>Файл:</b> <code>{utils.escape_html(filename)}</code>\n"
                f"<b>Статус:</b> {labels[status]}\n"
                f"<b>SHA-256:</b> <code>{digest}</code>\n\n"
                f"{details}\n\n"
                "<i>Это статический анализ, а не полноценный антивирус. "
                "Он не гарантирует обнаружение всех вредоносных действий. "
                "Никакой код не запускался и не сохранялся на диск.</i>"
            )
            if len(findings) > 12:
                result += f"\nДополнительных находок: {len(findings) - 12}."
            await utils.answer(status_message, result)
        except (ValueError, UnicodeError) as exc:
            await utils.answer(
                status_message,
                f"❌ Проверка не выполнена: {utils.escape_html(str(exc))}",
            )
        except requests.RequestException:
            logger.warning("Remote module scan request failed", exc_info=True)
            await utils.answer(
                status_message,
                "❌ Не удалось получить исходный код. Проверь ссылку и доступность сайта.",
            )
        except Exception:
            logger.exception("Remote module static audit failed")
            await utils.answer(
                status_message,
                "❌ Ошибка проверки. Модуль не устанавливался и не запускался.",
            )
