"""compose.py — сообщение из строки очереди и из сводки: чистые функции, без сети и без агента.

Текст — шаблон тройки (событие, вариант, роль адресата) с поясом показа; не сошлось с каталогом (`flaw`),
шаблона нет, шаблон упал или поля не разобрать — запасная строка с именем события, в журнал — без значений
полей (в них имена и адреса людей). Ссылки: экраны своего бота — адресами `/start` с меткой «-n» (из
уведомления экран открывается новым сообщением внизу), чаты ботов и аккаунты людей — адресами, которые
дочитал `reads`; адреса нет — остаётся текст. Клавиатура — по действиям строки (`actions`). Звук — признак
`quiet` строки или сводки: беспокоить ли ночью, решает очередь; тихих часов бот не читает.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import tzinfo
from typing import Any, Callable, Final, Literal, Mapping

from aiogram.types import InlineKeyboardMarkup

from awgbot.agent.notify.eventq.model import Digest, Event
from awgbot.bot import links as screen_links
from awgbot.bot.events import actions
from awgbot.bot.events.reads import Extras
from awgbot.render import digest as digest_words
from awgbot.render import events as templates
from awgbot.render import links as grammar

log = logging.getLogger("awgbot.bot.events")

Href = Callable[[str, int], str | None]
# метки экранов своего бота → параметр `/start`
_SCREENS: Final[Mapping[str, Callable[[int], str]]] = {
    "slot": lambda n: grammar.param(grammar.GW, n),
    "profile": lambda n: grammar.param(grammar.CL, n),
    "device": lambda n: grammar.param(grammar.DEV, n),
    "drift": lambda n: grammar.build("drift", ref=n),
}
SCREENS: Final = frozenset(_SCREENS)


@dataclass(frozen=True)
class Note:
    """Что отправить: текст (у документов — подпись), клавиатура, без звука ли, вид и файлы копии."""
    text: str
    markup: InlineKeyboardMarkup
    silent: bool
    kind: Literal["text", "documents"] = "text"
    files: tuple[int, ...] = ()


def screen_href(username: str) -> Href:
    """Адреса меток экранов своего бота (`https://t.me/<бот>?start=…`, без метки «-n»); без имени бота и
    для прочих меток — `None`."""
    def href(kind: str, ident: int) -> str | None:
        build = _SCREENS.get(kind)
        if build is None or not username or ident <= 0:
            return None
        return f"https://t.me/{username}?start={build(ident)}"
    return href


def fields_of(event: Event) -> dict[str, Any] | None:
    """Поля строки; не JSON-объект — `None`."""
    try:
        value = json.loads(event.fields or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _name(event: Event) -> str:
    return f"{event.kind}.{event.variant}" if event.variant else str(event.kind)


def _text(event: Event, fields: dict[str, Any] | None, tz: tzinfo) -> str | None:
    """Размеченный текст шаблона или `None` (показать запасную строку)."""
    if event.flaw or fields is None:
        return None
    found = templates.find(event.kind, event.variant, event.to.role)
    if found is None:
        log.warning("events: шаблона %s для роли %s нет", _name(event), event.to.role)
        return None
    try:
        return found.marked(fields, tz)
    except Exception as e:                                # noqa: BLE001 — шаблон не роняет доставку
        log.warning("events: шаблон %s упал: %s", _name(event), type(e).__name__)
        return None


def resolve(marked: str, href: Href, extras: Extras) -> str:
    """Метки — адресами: экраны своего бота (`href`, затем метка «-n»), чаты и аккаунты — по `extras`."""
    def put(kind: str, ident: int) -> str | None:
        if kind in SCREENS:
            return href(kind, ident)
        return extras.links.get((kind, ident))
    return screen_links.mark_new(templates.resolve_refs(marked, put))


def note(event: Event, *, tz: tzinfo, href: Href, extras: Extras, snap: str = "") -> Note:
    """Сообщение строки одному адресу. `snap` — параметр снимка «весь список» (`snaps.lost_rows`)."""
    fields = fields_of(event)
    marked = _text(event, fields, tz)
    text = resolve(marked, href, extras) if marked is not None else templates.fallback(_name(event))
    keyboard = actions.markup(event.actions, fields or {}, snap)
    if extras.files:
        return Note(text, keyboard, event.quiet, "documents", tuple(extras.files))
    return Note(text, keyboard, event.quiet)


def fallback(event: Event, *, snap: str = "") -> Note:
    """Запасная строка той же строки — Telegram не разобрал разметку текста шаблона."""
    return Note(templates.fallback(_name(event)), actions.markup(event.actions, fields_of(event) or {}, snap),
                event.quiet)


def digest(d: Digest, *, role: str) -> Note:
    """Сводка одному адресату: группы и число, «Скрыть»; строка с командой терминала — администратору."""
    groups: dict[str, int] = {}
    for g in d.groups:
        groups[g.name] = groups.get(g.name, 0) + int(g.count)
    return Note(digest_words.marked(groups, int(d.mailed), role), actions.hide_only(), d.quiet)


__all__ = ["Href", "Note", "SCREENS", "digest", "fallback", "fields_of", "note", "resolve", "screen_href"]
