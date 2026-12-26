"""scan.py — часть пакета lists/msgs: чистые разборы отправленного HTML и инлайн-клавиатуры (без базы и без
Telegram).

Ссылка на снимок в тексте — `<a href="https://t.me/<бот>?start=list-snap-<ключ>[-n]">подпись</a>` (параметр —
грамматика `render/links.py`, ссылка — `render/textfmt` `deep_link`), в богатом сообщении — кнопка-слово с данными
`go:<тот же параметр>` (`render/textfmt/rich` `go`). Снятие ссылки — подпись остаётся текстом:
видимое не меняется, HTML лишь короче. Клавиатура — JSON `InlineKeyboardMarkup`, как хранит запись; «Скрыть» —
данные кнопки `hd` или `hdk` (`store.msgs.HIDES`).
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable

from aiogram.types import InlineKeyboardMarkup

from awgbot.bot.store import msgs, snaps
from awgbot.render import links
from awgbot.render.textfmt import rich

SNAP = "snap"                   # вид экрана «весь список» для снимка события

_LINK = re.compile(r'<(?:a href="https://t\.me/[A-Za-z0-9_]+\?start=|tg-button type="callback_data" style="link" data="'
                   + re.escape(rich.GO) + ")" + re.escape(links.build(SNAP))
                   + r"-(?P<key>[a-z0-9]{%d})(?:-n)?\">(?P<label>.*?)</(?:a|tg-button)>" % snaps.KEY_LEN, re.S)


# токен команды подключения шлюза (`agent.wire.gwchan.jointoken.PREFIX`) со знаком тела: в нём закрытый ключ линка
_SECRET = re.compile(r"AWGJ1\.[A-Za-z0-9_-]")


def secret(html: str | None) -> bool:
    """В тексте — секрет, которому не место в базе бота."""
    return _SECRET.search(html or "") is not None


def keys(html: str | None) -> list[str]:
    """Ключи снимков, на которые ссылается текст, по порядку, без повторов."""
    out: list[str] = []
    for m in _LINK.finditer(html or ""):
        k = m.group("key")
        if k not in out:
            out.append(k)
    return out


def strip(html: str | None, dead: Iterable[str] | None) -> str:
    """Ссылки на снимки `dead` — подписью (текстом); прочие ссылки целы. Повтор ничего не меняет."""
    gone = set(dead or ())
    if not gone or not html:
        return html or ""
    return _LINK.sub(lambda m: m.group("label") if m.group("key") in gone else m.group(0), html)


def kb_json(markup: object) -> str:
    """Клавиатура метода — JSON для записи; не инлайн (reply-клавиатура, снятие) — пусто."""
    if isinstance(markup, InlineKeyboardMarkup) and markup.inline_keyboard:
        return markup.model_dump_json(exclude_none=True)
    return ""


def markup_from(kb: str | None) -> InlineKeyboardMarkup | None:
    """Клавиатура записи → объект для правки; пусто — None (кнопки снимаются)."""
    if not kb:
        return None
    try:
        data = json.loads(kb)
    except ValueError:
        return None
    rows = data.get("inline_keyboard") if isinstance(data, dict) else None
    if not rows:
        return None
    return InlineKeyboardMarkup.model_validate(data)


def without_hide(kb: str | None) -> str:
    """Клавиатура без ряда «Скрыть» (JSON); одиночная «Скрыть» — пусто (кнопок нет). Ряд, где «Скрыть» стоит
    рядом с другой кнопкой, теряет только её."""
    if not kb:
        return ""
    try:
        data = json.loads(kb)
    except ValueError:
        return ""
    rows = data.get("inline_keyboard") if isinstance(data, dict) else None
    kept = []
    for row in rows or []:
        if not isinstance(row, list):
            continue
        left = [b for b in row if isinstance(b, dict) and str(b.get("callback_data") or "") not in msgs.HIDES]
        if left:
            kept.append(left)
    if not kept:
        return ""
    return json.dumps({"inline_keyboard": kept}, ensure_ascii=False)


def has_hide(kb: str | None) -> bool:
    return msgs.kb_has_hide(kb)


def has_action(kb: str | None) -> bool:
    return msgs.kb_has_action(kb)


__all__ = ["SNAP", "has_action", "has_hide", "kb_json", "keys", "markup_from", "secret", "strip", "without_hide"]
