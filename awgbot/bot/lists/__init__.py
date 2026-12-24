"""lists — экран «весь список»: куда ведёт хвост «и ещё N» обрезанного списка.

Хвост строки-сводки — ссылка `?start=list-<вид>[-<ref>][-n]` (грамматика — `awgbot/render/links.py`); экран
собирается в момент открытия, листается страницами (`page`) и возвращает «назад» на экран-источник. Из
уведомления или следа события (метка «-n») экран открывается новым сообщением внизу, в шапке живого вида —
«сейчас»: данные на момент открытия, а не уведомления.

Каждый вид сам несёт установку и роли: маршрут списков стоит до маршрутов ролей и их фильтров не наследует,
поэтому вход из `/start` и нажатие `ListCB` сверяют роль до сборки строк. Чужая роль или незнакомый вид —
`None`/`False`: вызывающий покажет главную роли, без слова о том, что такой список существует. Роль вида —
выбор маршрута и рисования, не право на данные: можно ли читать данные вида, решает правило операции агента,
которую зовёт сборщик (отказ переводит общий разбор ошибок).

Виды регистрируют модули, которые их несут (`register`, как `screens.register`): вид `snap` — `kinds`, виды
разделов — модули разделов.

Части: `page` — разбиватель страниц экрана «весь список» и экранов-списков; `router` — нажатие `ListCB`;
`kinds` — вид `snap` (снимки событий, обе установки и все роли); `snapshot` — как источники пишут снимок
(одна схема на итоги, отчёты и уведомления); `msgs` — учёт и правка сообщений бота со ссылками на снимки,
«Скрыть» и итогом живого меню (посредник сессии, правка мёртвых ссылок, гашение меню в след, такт после
полуночи).
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from aiogram.types import Message

from awgbot.bot import paging, screens, show, tidy, ui
from awgbot.bot.callbacks import FriendCB, ListCB
from awgbot.bot.keyboards import common as kb
from awgbot.bot.lists import page as pages
from awgbot.bot.place import Place
from awgbot.bot.roles import BotRole
from awgbot.bot.store import Db
from awgbot.render.links import Link
from awgbot.render.lists import NOW, page_label
from awgbot.render.screen import head

log = logging.getLogger(__name__)

# показ и клавиатуры сами тянут этот пакет (разбиватель страниц): из них здесь берутся модули, а их имена —
# только в вызовах, когда загрузка уже закончилась
ANY_BRANCH = "*"


@dataclass
class View:
    """Что вид отдаёт экрану: шапка (значок и имя, имя экранировано), число в шапке, строки (готовый HTML),
    «назад», текст пустого списка целиком."""
    title: str
    rows: list[str] = field(default_factory=list)
    back: ui.Button | None = None
    count: str = ""
    empty: str = ""
    sep: str = "\n"                              # «\n\n» — строки с ведущим значком
    live: bool = True
    labels: tuple[int, ...] = ()                 # номера строк-подписей групп: страница продолжения повторяет подпись
    # номера строк, с которых начинаются группы (якорь k → anchors[k-1]); у группы без подписи — тоже,
    # поэтому это не labels
    anchors: tuple[int, ...] = ()
    at: str = ""                                 # «от 27.10 14:05 (UTC+3)» — снимок события, последним в шапке


Build = Callable[..., Awaitable[View | None]]


@dataclass(frozen=True)
class Kind:
    """Вид экрана: имя, установка (`main` | `gateway` | `*`), слова маршрута, которым он виден, сборщик
    `async build(ref, key, chat, **ctx) -> View | None` и `anchored` — ref есть номер группы, к которой ведёт
    хвост (`View.anchors`)."""
    name: str
    branch: str
    roles: tuple[str, ...]
    build: Build
    anchored: bool = False


_REGISTRY: dict[str, Kind] = {}


def register(kind: Kind) -> Kind:
    """Вид в реестр. Второй вид того же имени — ошибка сборки: молча заменённый вид показывал бы не тот
    список, который его зарегистрировал первым."""
    if kind.name in _REGISTRY:
        raise ValueError(kind.name)
    _REGISTRY[kind.name] = kind
    return kind


def kind_for(name: str, role: str, br: BotRole) -> Kind | None:
    """Вид, если он есть у этой установки и у этого слова маршрута."""
    k = _REGISTRY.get(name)
    if k is None or role not in k.roles or k.branch not in (br.name, ANY_BRANCH):
        return None
    return k


def screen_name(kind: str) -> str:
    """Имя списка для памяти страниц и листания (`PageCB.screen`)."""
    return f"ls_{kind}"


def _spans(view: View, chunks: list[list[str]]) -> list[list[int]]:
    """Номера строк по страницам; подпись группы последней строкой страницы — на следующую."""
    spans: list[list[int]] = []
    at = 0
    for c in chunks:
        spans.append(list(range(at, at + len(c))))
        at += len(c)
    for n in range(len(spans) - 1):
        if len(spans[n]) > 1 and spans[n][-1] in view.labels:
            spans[n + 1].insert(0, spans[n].pop())
    return spans


async def render(kind: str, *, role: str, br: BotRole, ref: int = 0, key: str = "", new: bool = False,
                 page: int = 0, place: Place, anchor: int = 0, **ctx: Any) -> screens.Parts | None:
    """(текст, клавиатура) экрана вида или None (вида нет у роли, сборка упала). anchor — номер группы (с 1, по
    `View.anchors`): открыть страницу, где она начинается (хвост второй группы ведёт к ней, а не на первую
    страницу); страница запоминается. Группы нет — страница из памяти, как без якоря."""
    k = kind_for(kind, role, br)
    if k is None:
        return None
    ref, key = int(ref or 0), str(key or "")
    try:
        view = await k.build(ref, key, place.chat, role=role, br=br, **ctx)
    except Exception as e:                                # noqa: BLE001 — отмена задачи проходит мимо
        log.warning("lists: вид %s/%s не собрался: %s", kind, ref, e)
        return None
    if view is None:
        return None
    back_rows = [view.back or _menu(role, br)]
    if not view.rows:
        return view.empty or head(view.title), ui.rows(*back_rows)
    now = NOW if (view.live and new) else ""
    probe = head(view.title, meta=[view.count, page_label(98, 99), now, view.at])
    widest = max((pages.visible(view.rows[i]) for i in view.labels), default=0)
    chunks = pages.split(view.rows, pages.visible(probe) + 2 + (widest + 1 if view.labels else 0), view.sep,
                         pages.MAX_ROWS - 1 if view.labels else pages.MAX_ROWS,     # место под повтор подписи
                         pages.entities(probe) + max((pages.entities(view.rows[i]) for i in view.labels), default=0))
    spans = _spans(view, chunks)
    total = len(spans)
    cur = min(max(int(page or 0), 0), total - 1)
    if anchor and 0 < anchor <= len(view.anchors):
        target = view.anchors[anchor - 1]
        cur = next((n for n, sp in enumerate(spans) if target in sp), cur)
        paging.remember(place, screen_name(kind), ref, cur)
    top = head(view.title, meta=[view.count, page_label(cur, total), now, view.at])
    body = [view.rows[i] for i in spans[cur]]
    first = spans[cur][0] if spans[cur] else 0
    if body and first not in view.labels:
        label = max((i for i in view.labels if i < first), default=None)
        if label is not None:                             # группа началась на прошлой странице — подпись снова
            body.insert(0, view.rows[label])
    text = top + "\n\n" + view.sep.join(body)
    back = ListCB(kind=kind, ref=ref, key=key, new=1 if new else 0).pack()
    nav = kb.page_nav(screen_name(kind), ref, cur, cur > 0, cur < total - 1, back)
    return text, ui.rows(nav or None, *back_rows)


def _menu(role: str, br: BotRole) -> ui.Button:
    """«В меню» — на главную роли того, кто смотрит (у друга она своя)."""
    if role == show.INVITED:                              # у друга главная своя — раздел «Друг»
        return ui.to_menu(FriendCB(action="refresh"))
    return ui.to_menu(br.cb.menu())


async def first_page(ref: Link, *, role: str, br: BotRole, new: bool, place: Place, **ctx: Any) -> screens.Parts | None:
    """Экран вида по ссылке — с первой страницы или со страницы группы якоря; `new` — придёт новым сообщением.
    None — вида у роли нет или он не собрался."""
    k = kind_for(ref.kind, role, br)
    if k is None:
        return None
    paging.forget(place, screen_name(ref.kind), ref.ref)
    return await render(ref.kind, role=role, br=br, ref=ref.ref, key=ref.key, new=new, place=place,
                        anchor=ref.ref if k.anchored else 0, **ctx)


async def open_link(message: Message, db: Db, ref: Link, *, role: str, br: BotRole, **ctx: Any) -> bool:
    """Вход из `/start list-…` (`ref` — разобранная ссылка; `ctx` — данные обновления как есть, с соединением
    с агентом `link`, как у обработчиков): команда убирается из чата (служебная — и когда вида нет), экран — на
    месте живого меню или, с меткой «-n», новым сообщением. По ссылке — первая страница (или страница группы
    якоря). False — вида у роли нет: вызывающий покажет главную."""
    await tidy.forget_secret(message)
    parts = await first_page(ref, role=role, br=br, new=ref.new, place=Place.of(message), db=db, **ctx)
    if parts is None:
        return False
    await show.show_parts(message, db, *parts, new=ref.new)
    return True


__all__ = ["ANY_BRANCH", "Build", "Kind", "View", "first_page", "kind_for", "open_link", "register", "render", "screen_name"]
