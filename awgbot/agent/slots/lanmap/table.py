"""table.py — таблица адресов в туннеле на хосте (`route.lanmap_put`) вместе с таблицами слотов (порт `Policy.put`).

Таблица ставится образом целиком: записи «слот, линк, настоящая подсеть, адрес в туннеле» всех слотов (слот чужой
линии — тоже: его адреса держатся, пока шлюз не вернётся), всё пространство и префиксы слотов с записями.
Пространство выключено или подсетей нет — образ пустой, и служба хоста снимает таблицу.

Образ, поставленный последним, помнит агент (ключ `lanmap_text`: образ и загрузка хоста, при которой он встал):
тот же образ при той же загрузке и стоящей таблице второй раз не ставится. Таблицы нет в ядре
(`route.lanmap_present` — нет), хост перезагружался (другой `health.boot()`), прежний раз не встал (`lanmap_error`)
или стоит ли таблица, не узнать, — образ ставится заново (служба хоста тот же образ сама не трогает). Отказ,
занятость и молчание службы хоста — причина в `lanmap_error` (`Space.table_error`), следующий такт повторяет.

Таблицы слотов маршрутизации (`Policy.put`, путь зонда через линк слота) ставятся при каждой сверке у всех слотов:
порт идемпотентен, а таблица слота нужна, пока слот есть, — от подсетей она не зависит. Отказ порта — строка
журнала (раз на причину).
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Final

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots.lanmap import space as sp
from awgbot.agent.slots.lanmap.world import World, twins, world
from awgbot.agent.slots.model import SlotId, SlotRoute
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.core.route.model import LanEntry, LanPrefix
from awgbot.proto.errors import ApiError
from awgbot.proto.types import IfName, Net4, sys_text

log = logging.getLogger("awgbot.agent.slots")

ERROR_MAX: Final = 300                  # знаков причины отказа в `lanmap_error`


def image(w: World) -> tuple[list[LanEntry], list[LanPrefix]]:
    entries: list[LanEntry] = []
    for row in w.rows:
        for real, twin in twins(w, row):
            entries.append(LanEntry(slot=row.id, link=IfName(row.link_if), real=Net4(str(real)), twin=Net4(str(twin))))
    slots = sorted({e.slot for e in entries})
    return entries, [LanPrefix(slot=n, prefix=Net4(str(sp.slot_prefix(n, w.space)))) for n in slots]


def _canon(w: World, entries: list[LanEntry], prefixes: list[LanPrefix]) -> dict[str, Json]:
    return {"space": str(w.space), "entries": [[e.slot, str(e.link), str(e.real), str(e.twin)] for e in entries],
            "prefixes": [[p.slot, str(p.prefix)] for p in prefixes]}


class Table:
    """Сверка таблицы адресов в туннеле и таблиц слотов. Одна на часть: сверки из действий и такта идут по
    одной (образ сравнивается и записывается целиком)."""

    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._lock: Final = threading.Lock()
        self._said: dict[str, str] = {}             # о чём уже сказано в журнал: место → причина

    def _once(self, where: str, why: str, fmt: str, *args: object) -> None:
        """Тот же отказ на каждом такте — в журнал один раз, до смены причины."""
        if why and self._said.get(where) != why:
            log.warning(fmt, *args, why)
        self._said[where] = why

    def _boot(self) -> str | None:
        try:
            return str(self._ctx.health.boot().id)
        except (ApiError, HostRefused) as e:
            self._once("boot", str(e), "slots: загрузка хоста не прочитана: %s")
            return None

    def _standing(self, canon: dict[str, Json], boot: str | None) -> bool:
        """Образ уже стоит: тот же образ при той же загрузке, прежний раз встал, и таблица есть в ядре (пустой
        образ — таблицы и не должно быть)."""
        st = self._ctx.store.state
        saved = st.obj("lanmap_text")
        if saved.get("image") != canon or st.text("lanmap_error"):
            return False
        if boot is not None and saved.get("boot") != boot:
            return False
        if not canon.get("entries"):
            return True
        try:
            return self._ctx.host.lanmap_present()
        except (HostRefused, ApiError) as e:
            self._once("present", str(e), "slots: стоит ли таблица адресов в туннеле, не прочитано: %s")
            return False

    def _policies(self, w: World) -> None:
        policy = self._ctx.policy.get()
        for row in w.rows:
            try:
                policy.put(SlotRoute(slot=SlotId(row.id), link=IfName(row.link_if)))
                self._once(f"policy{row.id}", "", "")
            except (ApiError, HostRefused) as e:
                self._once(f"policy{row.id}", str(e), "slots: таблица слота %s (%s) не поставлена: %s",
                           row.id, row.link_if)

    def ensure(self) -> None:
        """Сверить сейчас. Таблица не встала — причина записана, отказ службы хоста отпущен (`HostRefused`)."""
        with self._lock:
            w = world(self._ctx)
            self._policies(w)
            entries, prefixes = image(w)
            canon = _canon(w, entries, prefixes)
            boot = self._boot()
            if self._standing(canon, boot):
                return
            st = self._ctx.store.state
            try:
                changed = self._ctx.host.lanmap_put(entries, Net4(str(w.space)), prefixes)
            except (HostRefused, ApiError) as e:
                why = str(e)
                if isinstance(e, HostRefused) and e.refusal.detail:
                    why = f"{e}: {e.refusal.detail}"
                self._once("table", why, "slots: таблица адресов в туннеле не поставлена: %s")
                error = sys_text(why, ERROR_MAX) or "-"
                if st.text("lanmap_error") != error:   # пустая запись будила бы такты соседей зря
                    with self._ctx.store.tx():
                        st.put("lanmap_error", error)
                raise
            self._once("table", "", "")
            saved = st.obj("lanmap_text")
            text: dict[str, Json] = {"image": canon, "boot": boot if boot is not None else saved.get("boot")}
            if saved != text or st.text("lanmap_error"):
                with self._ctx.store.tx():
                    st.put_json("lanmap_text", text)
                    st.drop("lanmap_error")
            if changed:
                log.info("slots: таблица адресов в туннеле — %s",
                         f"подсетей {len(entries)}" if entries else "снята")

    def tick(self) -> None:
        try:
            self.ensure()
        except (HostRefused, ApiError):
            pass                                # причина записана и сказана; следующий такт повторит


__all__ = ["Table", "image"]
