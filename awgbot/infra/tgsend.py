"""
tgsend.py — отправить админу одно сообщение ИЗ ПРОЦЕССА, где бота нет.

Нужен ровно в одном классе случаев: что-то важное происходит не в боте, а в
установщике, CLI или systemd-таймере, и узнать об этом человек обязан сразу.
Первый такой случай — файервол: правка списка адресов входа ставится на
проверку со сроком, и администратор должен сразу увидеть в чате, что и кем
начато, — чат работает независимо от того, заперт вход на сервер или нет.

Никакого aiogram: стандартная библиотека и один POST. Здесь не нужен ни
планировщик, ни тихие часы (сообщение про обратный отсчёт не откладывают), ни
ретраи — не доставили, значит остаётся путь через CLI, о котором тут же и
написано.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from awgbot.common import config
from awgbot.util import net4

log = logging.getLogger("awgbot.tgsend")
_API = "https://api.telegram.org"
_TIMEOUT = 10


def send(text: str, buttons: list[tuple[str, str]] | None = None,
         chat_id: int | None = None) -> bool:
    """Сообщение админу. buttons — [(подпись, callback_data)], по кнопке в
    строке. True — доставлено. Любая ошибка гасится: вызывающий не должен
    падать из-за недоступного Telegram."""
    return post(text, buttons, chat_id) != 0


def post(text: str, buttons: list[tuple[str, str]] | None = None,
         chat_id: int | None = None) -> int:
    """То же, но в ответ — номер сообщения (0 — не доставлено): по нему это же
    сообщение потом убирают, когда его сменил итог (`retire`)."""
    got = _call("sendMessage", {}, text, buttons, chat_id)
    try:
        return int((got or {}).get("message_id") or 0)
    except (TypeError, ValueError):
        return 0


def retire(message_id: int, chat_id: int | None = None) -> bool:
    """Убрать своё прежнее сообщение, которое сменил итог: удалить, а не вышло
    (слишком старое) — хотя бы снять с него кнопки, чтобы под ним не осталось
    действия, которое уже не к чему. False — не вышло ни то, ни другое."""
    if not message_id:
        return False
    ident = {"message_id": str(int(message_id))}
    if _call("deleteMessage", ident, None, None, chat_id) is not None:
        return True
    return _call("editMessageReplyMarkup", ident, None, [], chat_id) is not None


def _call(method: str, extra: dict[str, str], text: str | None, buttons: list[tuple[str, str]] | None,
          chat_id: int | None) -> dict | None:
    """Один POST к Bot API; ответ `result` или None при любом отказе."""
    token, chat = config.BOT_TOKEN, chat_id or config.ADMIN_ID
    if not token or not chat:
        return None
    params = {"chat_id": str(chat), **extra}
    if text is not None:
        params.update({"text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"})
    if buttons is not None:
        params["reply_markup"] = json.dumps({
            "inline_keyboard": [[{"text": t, "callback_data": d}] for t, d in buttons]})
    try:
        req = urllib.request.Request(f"{_API}/bot{token}/{method}",
                                     data=urllib.parse.urlencode(params).encode(),
                                     method="POST")
        with net4.urlopen(req, timeout=_TIMEOUT) as resp:         # только IPv4
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        log.warning("%s: не отправлено админу: %s", method, e)
        return None
    if not isinstance(body, dict) or not body.get("ok"):
        return None
    result = body.get("result")
    return result if isinstance(result, dict) else {}
