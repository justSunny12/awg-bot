"""lists.py — общие списки: поход за ними по сроку, учёт исходов источников, слова об источниках.

Последний скачанный список хранится в состоянии модуля и переживает перезапуск процесса: сверка после
старта отдаёт резолверу его, а не пустой набор, и недоступные в этот момент источники доступ не выключают.
Пока списка не было ни разу (свежая установка), первый такт качает сразу, не дожидаясь срока
`routing_lists_next` (без списков доступ не действует вовсе). Срок следующего похода — с разбросом:
«шесть часов с прошлого» внутри такта давало бы метроном. Недоступность источника не ошибка: прежний список
остаётся в силе — застывший список покрывает большинство сервисов, пустой не покрывает ни одного.
Загрузка — снаружи замка перестройки: под ним ждёт такт живости.

Исходов у источника четыре, и чинятся они в разных местах: отдал записи; не ответил (наша связь); ответил
404/410 (файл переехал); ответил, а разбирать нечего (сменился формат). Тревога — не по первой неудаче: сеть
моргает, а хранилище отдаёт 429 на минуты; первая попытка и три добора с паузой. Пустой ответ добором не
проверяется: следующая попытка вернёт то же. Источник, ни разу не отдававший записей, — сравнивать не с
чем. О смене состояния — слово раз на смену, и о восстановлении тоже.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Final

from awgbot.agent.routing import engine, sync
from awgbot.agent.routing._core import Core
from awgbot.agent.routing.domains.parse import domain_list
from awgbot.agent.routing.model import GUEST, LISTS_EXPORT_MAX, LISTS_KIND, Lists, Source, SourceBad
from awgbot.agent.routing.store import LISTS_AT, LISTS_CACHE, LISTS_NEXT, SourceRow
from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, sys_text

log = logging.getLogger("awgbot.agent.routing")

TRIES: Final = 4                         # первая попытка и три добора
RETRY_S: Final = 300                     # пауза между ними
_BAD: Final[dict[str, SourceBad]] = {"down": "down", "gone": "gone", "empty": "empty"}


def note(c: Core, url: str, count: int, err: str, code: int) -> bool:
    """Исход обращения к источнику; `True` — нужен скорый повтор."""
    row = c.store.source(url)
    if count:
        c.store.source_put(SourceRow(url, count, "", row.err, 0, row.said))
        return False
    if not row.count:
        return False                                     # ни разу не отдавал — сравнивать не с чем
    if not err:
        c.store.source_put(SourceRow(url, row.count, "empty", row.err, row.fails, row.said))
        return False
    fails = row.fails + 1
    bad = row.bad
    if fails >= TRIES:
        bad = "gone" if code in (404, 410) else "down"   # 404/410 добором не лечится, но правило одно
    c.store.source_put(SourceRow(url, row.count, bad, err, fails, row.said))
    return fails < TRIES


def update(c: Core, *, force: bool) -> int:
    now = c.epoch()
    every = c.lists_hours() * 3600
    cached = len(c.lists_held() or [])
    if not force:
        nxt = c.store.get(LISTS_NEXT)
        if cached and nxt.isdigit() and now < int(nxt):
            return cached
    c.store.put(LISTS_NEXT, str(now + int(c.spread(every))))
    home: list[str] = []
    retry = False
    for url in c.lists_urls():
        body, err, code = c.net.fetch(url)
        got = domain_list(body) if body else []
        retry |= note(c, url, len(got), err, code)
        home.extend(got)
    changed = False
    with c.mutation:
        if home:
            fresh = sorted(set(home))
            changed = fresh != c.mem.lists
            c.mem.lists = fresh
            c.store.put(LISTS_CACHE, "\n".join(fresh))
            c.store.put(LISTS_AT, str(now))
        elif c.mem.lists is None:
            c.mem.lists = []
        if retry:
            # неудача не съедает окно: 429 живёт минуты, а окно — часы
            c.store.put(LISTS_NEXT, str(now + RETRY_S))
        engine.invalidate(c)
    size = len(c.mem.lists or [])
    log.info("routing: общие списки — %d записей", size)
    if changed:
        sync.reconcile(c)
    return size


def told(c: Core) -> None:
    for url in c.lists_urls():
        row = c.store.source(url)
        if row.bad == row.said:
            continue
        counted: dict[str, Any] = {"url": url}
        if row.count:
            counted["count"] = int(row.count)
        tried: dict[str, Any] = {"url": url, "tries": TRIES}
        if row.err:
            tried["os"] = sys_text(" ".join(row.err.split()), 500)
        with c.store.tx():
            c.store.source_put(SourceRow(url, row.count, row.bad, row.err, row.fails, row.bad))
            if not row.bad:
                c.events.emit(ev.evt_regionalRouting_lists_source_restored, "", counted)
            elif row.bad in ("down", "gone"):
                c.events.emit(ev.evt_regionalRouting_lists_update_failed, row.bad, tried)
            else:
                c.events.emit(ev.evt_regionalRouting_lists_update_failed, "empty", counted)


def tick(c: Core) -> None:
    """Такт `routing.lists`: доступ развёрнут и включён — поход по сроку (или сразу при пустом кэше), слова."""
    if c.slots.base_link() is None or not c.on():
        return
    update(c, force=False)
    told(c)


def lists(c: Core) -> Lists:
    raw = c.store.get(LISTS_AT)
    at = Moment(datetime.fromtimestamp(int(raw), STORE_TZ).isoformat(timespec="seconds")) if raw.isdigit() else None
    sources = []
    for url in c.lists_urls():
        row = c.store.source(url)
        sources.append(Source(url=url, count=int(row.count), bad=_BAD.get(row.bad)))
    return Lists(count=len(c.lists_held() or []), updated_at=at, sources=sources)


def export(c: Core) -> dict[str, list[str]]:
    """Последний сохранённый общий список — резерву в пакет: вид → строки (пустых нет), не больше потолка; списка
    ещё не было или он пуст — пусто."""
    held = [ln for ln in (c.lists_held() or []) if ln]
    return {LISTS_KIND: held[:LISTS_EXPORT_MAX]} if held else {}


def refresh(c: Core) -> Lists:
    """Обновить сейчас, без срока — и при выключенном доступе."""
    if c.guest:
        raise ApiError("failed", {"why": GUEST})
    update(c, force=True)
    told(c)
    return lists(c)


__all__ = ["RETRY_S", "TRIES", "export", "lists", "note", "refresh", "tick", "told", "update"]
