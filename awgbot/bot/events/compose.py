"""compose.py — сообщение из строки очереди и из сводки: чистые функции, без сети и без агента.

Текст — шаблон тройки (событие, вариант, роль адресата) с поясом показа; не сошлось с каталогом (`flaw`),
шаблона нет, шаблон упал или поля не разобрать — запасная строка с именем события, в журнал — без значений
полей (в них имена и адреса людей). Ссылки: экраны своего бота — адресами `/start` с меткой «-n» (из
уведомления экран открывается новым сообщением внизу), чаты ботов и аккаунты людей — адресами, которые
дочитал `reads`, хвост «и ещё N» отчёта о восстановлении — адресом снимка (`snaps.lost_rows`); адреса нет —
остаётся текст. Клавиатура — по действиям строки (`actions`); живое сообщение хода (`live` без `live_end`) без
действий — без клавиатуры: его перерисовывают такты хода, «Скрыть» под ним не ставили. Звук — признак `quiet`
строки или сводки: беспокоить ли ночью, решает очередь; тихих часов бот не читает.

Файлы копии были, но не открылись (`Extras.lost`) — `note` отвечает `Lost`, а не сообщением: показать адресу
нечего, и цикл доставки разбирает это исходом адреса «прочее» (`other`), а не отправкой текста без файлов.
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
from awgbot.render import restore as restore_words

log = logging.getLogger("awgbot.bot.events")

Href = Callable[[str, int], str | None]
# метки экранов своего бота → параметр `/start`
_SCREENS: Final[Mapping[str, Callable[[int], str]]] = {
    "slot": lambda n: grammar.param(grammar.GW, n),
    "profile": lambda n: grammar.param(grammar.CL, n),
    "device": lambda n: grammar.param(grammar.DEV, n),
    "drift": lambda n: grammar.build("drift", ref=n),
}
# метки экранов без номера: у списка его нет, в метке стоит 0
_LISTS: Final[Mapping[str, str]] = {"gateways": grammar.GATEWAYS}
SCREENS: Final = frozenset({*_SCREENS, *_LISTS})


@dataclass(frozen=True)
class Note:
    """Что отправить: текст (у документов — подпись), клавиатура (нет — без кнопок), без звука ли, вид и файлы
    копии."""
    text: str
    markup: InlineKeyboardMarkup | None
    silent: bool
    kind: Literal["text", "documents"] = "text"
    files: tuple[int, ...] = ()


@dataclass(frozen=True)
class Lost:
    """Показать адресу нечего: файлы копии были, но не открылись. `name` — имя события для журнала."""
    name: str


def screen_href(username: str) -> Href:
    """Адреса меток экранов своего бота (`https://t.me/<бот>?start=…`, без метки «-n»); без имени бота и
    для прочих меток — `None`."""
    def href(kind: str, ident: int) -> str | None:
        build = _SCREENS.get(kind)
        param = _LISTS.get(kind) or (build(ident) if build is not None and ident > 0 else "")
        return f"https://t.me/{username}?start={param}" if username and param else None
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
    if event.flaw:
        log.warning("events: %s не сошлось с каталогом (%s)", _name(event), event.flaw)
        return None
    if fields is None:
        log.warning("events: поля %s не JSON-объект", _name(event))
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


def resolve(marked: str, href: Href, extras: Extras, more: str = "") -> str:
    """Метки — адресами: экраны своего бота (`href`), хвост «и ещё N» — `more` (затем у тех и других метка «-n»),
    чаты и аккаунты — по `extras`."""
    def put(kind: str, ident: int) -> str | None:
        if kind in SCREENS:
            return href(kind, ident)
        if kind == restore_words.MORE:
            return more or None
        return extras.links.get((kind, ident))
    return screen_links.mark_new(templates.resolve_refs(marked, put))


def keyboard(event: Event, fields: Mapping[str, Any] | None) -> InlineKeyboardMarkup | None:
    """Клавиатура строки; живое сообщение хода без действий — без клавиатуры."""
    if event.live and not event.live_end and not event.actions:
        return None
    return actions.markup(event.actions, {**(fields or {}), actions.BY: int(event.slot or 0)})


def note(event: Event, *, tz: tzinfo, href: Href, extras: Extras, more: str = "") -> Note | Lost:
    """Сообщение строки одному адресу или `Lost` (файлы копии не открылись — исход адреса `other`). `more` —
    адрес снимка всех не вставших устройств для хвоста «и ещё N» (`snaps.lost_rows`)."""
    if extras.lost:
        return Lost(_name(event))
    fields = fields_of(event)
    marked = _text(event, fields, tz)
    text = (resolve(extras.source, href, extras)
            + (resolve(marked, href, extras, more) if marked is not None else templates.fallback(_name(event))))
    markup = keyboard(event, fields)
    if extras.files:
        return Note(text, markup, event.quiet, "documents", tuple(extras.files))
    return Note(text, markup, event.quiet)


def fallback(event: Event) -> Note:
    """Запасная строка той же строки — Telegram не разобрал разметку текста шаблона."""
    return Note(templates.fallback(_name(event)), keyboard(event, fields_of(event)), event.quiet)


def digest(d: Digest, source: str = "", href: Href | None = None) -> Note:
    """Сводка одному адресату: группы и число, «Скрыть»; `source` — какой шлюз накопил (у сводки своей установки пусто)."""
    groups: dict[str, int] = {}
    for g in d.groups:
        groups[g.name] = groups.get(g.name, 0) + int(g.count)
    head = resolve(source, href or (lambda kind, ident: None), Extras())
    return Note(head + digest_words.marked(groups, int(d.mailed)), actions.hide_only(), d.quiet)


__all__ = ["Href", "Lost", "Note", "SCREENS", "digest", "fallback", "fields_of", "keyboard", "note", "resolve",
           "screen_href"]
