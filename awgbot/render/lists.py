"""lists.py — слова экранов-списков и снимка события («весь список»): метка страницы; путь, шапка и строки снимка;
«больше нет» и «больше не хранится»; хвост снимка.

Снимок — богатый экран: путь (главная роли, экран-источник, если он известен, и «Список»), шапка снимка — его
заголовок, число и момент события, — строки страницы, листание, панель роли. Строки — готовый HTML, записанный
раньше, в том числе прежней версией: формат записи не меняется, поэтому вид строки решается по ней самой. Строка
«`запись` — причина» встаёт в таблицу из двух колонок, только когда так устроены все строки снимка (последней может
быть хвост «… и ещё N»); иначе — строками абзаца. Ссылка `t.me/…?start=` на экран бота в богатом сообщении
становится дверью: так она открывает экран на месте меню, а не командой в чате.

Бот разбивает список на страницы и хранит снимки сам; здесь только то, что человек видит. Числа хранилища (сколько
снимков держит чат, сколько дней живёт снимок) приходят аргументами: констант бота `render` не знает.
"""
from __future__ import annotations

import html
import re
from collections.abc import Callable, Sequence
from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.screen import head
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

STEP: Final = Step("Список")          # последний шаг пути снимка: его заголовок — в шапке, в пути он не встаёт
CARD_STEP: Final = "Шлюз"                 # шаг к карточке шлюза: имени в пути снимка нет
SNAP_GONE: Final = "Этого списка больше нет"
# хвост снимка после «… и ещё N — »: отрезанное хранилищем — в журнале; чего источник не дал — нигде
_TAIL_IN_LOG: Final = "полный список в журнале бота"
_TAIL_LEFT_OUT: Final = "в снимок не вошли"
# «`запись` — причина»: запись — один `<code>` без разметки внутри, причина — непустой остаток
_PAIR: Final = re.compile(r"(<code>[^<>]*</code>) — (\S.*)", re.S)
_LINK: Final = re.compile(r'<a href="https://t\.me/[A-Za-z0-9_]+\?start=([A-Za-z0-9_-]{1,64})">(.*?)</a>', re.S)
_TAGS: Final = re.compile(r"<[^>]+>")


def page_label(cur: int, total: int) -> str:
    """«стр. 2 из 3» в шапке — только когда страниц больше одной; cur — с нуля."""
    return f"стр. {cur + 1} из {total}" if total > 1 else ""


def when(clock: Clock, at: Moment) -> str:
    """Момент снимка на богатом экране (смотрящему, чей пояс боту не известен, — тегом времени); нечитаемый — пусто."""
    try:
        return clock.tg_dt(at)
    except (ValueError, TypeError):
        return ""


def snap_head(title: str, n: int, at: str) -> str:
    """Шапка снимка: заголовок (HTML источника), число элементов и «от <момент>» — данные на момент события."""
    return rich.para(head(_one_line(title), meta=[str(n) if n else "", f"от {at}" if at else ""]))


def snap_stale(at: str, why: str, per_chat: int, days: int) -> str:
    """Снимка больше нет: вытеснен новыми (`evicted` — чат держит не больше per_chat снимков) или протух (срок
    days дней). at — момент снимка (`when`), пусто — без него."""
    said = f"Список от {at} больше не хранится" if at else "Этот список больше не хранится"
    if why == "evicted":
        return f"{said}: бот держит {per_chat} последних списков чата"
    return f"{said}: списки событий бот хранит {days} дней"


def snap_tail(left: int, missing: int, cut_here: bool, note: str = "") -> str:
    """Последняя строка снимка, когда вошли не все: «… и ещё N — …». missing — сколько элементов источник не
    передал строками (в журнале их нет); cut_here — хранилище обрезало и само (отрезанное — в журнале); note —
    чем кончить строку, когда остаток лежит не в журнале этого бота."""
    if note:
        tail = note
    elif missing and cut_here:
        tail = f"{missing} {_TAIL_LEFT_OUT}, остальные — в журнале бота"
    else:
        tail = _TAIL_LEFT_OUT if missing else _TAIL_IN_LOG
    return f"… и ещё {left} — {tail}"


def bare(title: str) -> str:
    """Имя экрана без значка — шаг пути (простой текст)."""
    return title.split(" ", 1)[-1]


def _one_line(row: str) -> str:
    # перевод строки внутри абзаца богатого сообщения Telegram читает пробелом
    return row.replace("\n", "<br>")


def doors(row: str, screen: Callable[[str], str | None]) -> str:
    """Ссылки строки на экраны бота — дверями. `screen` — параметр двери по параметру ссылки (метку «-n» снимает
    вызывающий) или None: ссылка не на экран, она остаётся как есть. Подпись двери — видимый текст ссылки."""
    def door(m: re.Match[str]) -> str:
        to = screen(m[1])
        if to is None or len((rich.GO + to).encode()) > rich.DATA_MAX:
            return m[0]
        return rich.go(to, html.unescape(_TAGS.sub("", m[2])).replace("\n", " ") or to)
    return _LINK.sub(door, row) if "?start=" in row else row


def pair(row: str) -> tuple[str, str] | None:
    """Строка «`запись` — причина» двумя ячейками; иначе None."""
    m = _PAIR.fullmatch(row)
    return None if m is None else (m[1], m[2])


def tabled(rows: Sequence[str]) -> bool:
    """Снимок — таблица: каждая строка, кроме последней (хвост «… и ещё N»), раскладывается в две колонки."""
    return bool(rows) and all(pair(r) for r in rows[:-1]) and (len(rows) > 1 or pair(rows[0]) is not None)


def snap_rows(rows: Sequence[str], table: bool) -> str:
    """Строки страницы: таблицей (строка не по форме — одной ячейкой) или абзацем."""
    if not rows:
        return ""
    if table:
        return rich.table([pair(r) or (_one_line(r),) for r in rows])
    return rich.para(*map(_one_line, rows))


def snap_page(steps: Sequence[Step], top: str, rows: str, turns: str, page: str) -> str:
    """Снимок: путь со страницей, шапка (`snap_head`), строки (`snap_rows`), листание."""
    return rich.path(*steps, STEP, page=page) + top + rows + turns


def snap_gone(steps: Sequence[Step], said: str) -> str:
    """Снимка нет, он чужой, протух или вытеснен: путь и почему."""
    return rich.path(*steps, STEP) + rich.para(said)


__all__ = ["CARD_STEP", "SNAP_GONE", "STEP", "bare", "doors", "page_label", "pair", "snap_gone", "snap_head", "snap_page", "snap_rows",
           "snap_stale", "snap_tail", "tabled", "when"]
