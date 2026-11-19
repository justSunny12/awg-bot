"""store.py — хранилище модуля gw.host: ключи состояния `st_gw_host`.

- `seen` — факты последнего такта (`Seen`: линк, аплинк, юнит) и живость линка для `peers.alive`: итог и момент
  последнего замера, «линк лежит с»;
- `month`, `month_got` — месячный счёт линка (накопитель `month.py`) и месяц, цифры которого уже продолжены
  блоком копии с сервера;
- `issued_at` — метка выпуска применённого (момент);
- `uplink_txn` (секрет) — журнал транзакции аплинка: интерфейс, прежние ключи признания, отметка «откат отложен»;
  пишется до первого изменения на хосте и стирается, только когда откат исполнен или отказал по существу; запись и
  уборка журнала, не прошедшие в базу, — `WriteFailed` (вызывающий решает, что делать с хостом);
- `uplink_pin` — адрес аплинка, приколотый записью у авторитетного сервера: адрес, срок по часам стены, длина
  срока (перезапуск агента в окно TTL прикол не теряет).

Все ключи — счётчики установки: в реплику и в резервную копию не едут. Прежний конфиг линка на время транзакции
env + link в базу не пишется: после перезапуска агента его никто не читает, откат берёт его из памяти.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import ContextManager, Final, Mapping

from awgbot.agent.gw.host.model import Link, Plumbing, Uplink
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.proto import codec, owners
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

OWNER: Final = "agent.gw.host"
MODULE: Final = "gw.host"
SEEN: Final = "seen"
MONTH: Final = "month"
MONTH_GOT: Final = "month_got"
ISSUED_AT: Final = "issued_at"
UPLINK_TXN: Final = "uplink_txn"
UPLINK_PIN: Final = "uplink_pin"


class WriteFailed(Exception):
    """Запись журнала транзакции аплинка не прошла в базу (места на карте нет, база занята дольше срока ожидания)."""


@dataclass(frozen=True)
class Seen:
    """Факты последнего такта. `alive_ok` — поднят ли линк по последнему замеру (`None` — не мерили или служба
    хоста молчала), `alive_at` — когда мерили, `down_since` — с какого замера лежит."""
    link: Link
    uplink: Uplink
    plumbing: Plumbing
    alive_ok: bool | None = None
    alive_at: Moment | None = None
    down_since: Moment | None = None


@dataclass(frozen=True)
class Journal:
    """Журнал транзакции аплинка: интерфейс, прежние ключи признания (`None` — строки не было), когда начата,
    откат уже пробовали при живом агенте."""
    iface: str
    pub: str | None
    prev_pub: str | None
    at: str
    pending: bool = False


@dataclass(frozen=True)
class Pin:
    """Прикол адреса аплинка: адрес, до какого момента (секунды эпохи по часам стены), длина срока."""
    ip: str
    until: float
    span: float


def table_of(owner: str) -> str:
    """Таблица состояния владельца — по записи реестра владения (имя таблицы строкой — только у шва)."""
    return next(r.name for r in owners.load().of_kind("state") if r.owner == owner)


def _json(raw: str | None) -> object:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False, clock: Clock | None = None) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    # ── факты такта ─────────────────────────────────────────────────────────
    def seen(self) -> Seen | None:
        """Факты последнего такта; такта не было или запись не разбирается — `None`."""
        raw = _json(self._state.get(SEEN))
        if raw is None:
            return None
        try:
            got = codec.decode(Seen, raw)
        except (ApiError, ValueError, TypeError, KeyError):
            return None
        return got if isinstance(got, Seen) else None

    def seen_put(self, seen: Seen) -> None:
        self._state.put(SEEN, json.dumps(codec.encode(Seen, seen), ensure_ascii=False, sort_keys=True),
                        skip_same=True)

    # ── месячный счёт ───────────────────────────────────────────────────────
    def month(self) -> dict[str, object]:
        raw = _json(self._state.get(MONTH))
        return dict(raw) if isinstance(raw, dict) else {}

    def month_put(self, acc: Mapping[str, object]) -> None:
        self._state.put(MONTH, json.dumps(dict(acc), sort_keys=True), skip_same=True)

    def month_got(self) -> str:
        return self._state.get(MONTH_GOT) or ""

    def month_got_put(self, month: str) -> None:
        self._state.put(MONTH_GOT, month, skip_same=True)

    # ── метка выпуска ───────────────────────────────────────────────────────
    def issued_at(self) -> str:
        return self._state.get(ISSUED_AT) or ""

    def issued_at_put(self, at: Moment) -> None:
        self._state.put(ISSUED_AT, str(at), skip_same=True)

    # ── журнал транзакции аплинка ───────────────────────────────────────────
    def journal(self) -> Journal | None:
        """Журнал транзакции аплинка; нет — `None`. Запись не по форме — журнал без прежних ключей (откат всё равно
        нужен: транзакция начиналась)."""
        if not self._state.has(UPLINK_TXN):
            return None
        raw = _json(self._state.get(UPLINK_TXN))
        src = raw if isinstance(raw, dict) else {}

        def key(name: str) -> str | None:
            v = src.get(name)
            return v if isinstance(v, str) and v else None
        return Journal(iface=str(src.get("iface") or ""), pub=key("pub"), prev_pub=key("prev_pub"),
                       at=str(src.get("at") or ""), pending=src.get("pending") is True)

    def journal_put(self, j: Journal) -> None:
        """Записать журнал; не прошло в базу — `WriteFailed`."""
        try:
            self._state.put(UPLINK_TXN, json.dumps({"iface": j.iface, "pub": j.pub, "prev_pub": j.prev_pub,
                                                    "at": j.at, "pending": j.pending}, sort_keys=True))
        except sqlite3.Error as e:
            raise WriteFailed(str(e)) from e

    def journal_drop(self) -> None:
        """Убрать журнал; не прошло в базу — `WriteFailed`."""
        try:
            self._state.delete(UPLINK_TXN)
        except sqlite3.Error as e:
            raise WriteFailed(str(e)) from e

    # ── прикол адреса аплинка ───────────────────────────────────────────────
    def pins(self) -> dict[str, Pin]:
        raw = _json(self._state.get(UPLINK_PIN))
        out: dict[str, Pin] = {}
        if not isinstance(raw, dict):
            return out
        for iface, v in raw.items():
            if not isinstance(v, dict):
                continue
            try:
                out[str(iface)] = Pin(ip=str(v["ip"]), until=float(v["until"]), span=float(v["span"]))
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def pins_put(self, pins: Mapping[str, Pin]) -> None:
        if not pins and not self._state.has(UPLINK_PIN):
            return
        self._state.put(UPLINK_PIN, json.dumps({k: {"ip": p.ip, "until": p.until, "span": p.span}
                                                for k, p in sorted(pins.items())}, sort_keys=True), skip_same=True)


__all__ = ["ISSUED_AT", "Journal", "MODULE", "MONTH", "MONTH_GOT", "OWNER", "Pin", "SEEN", "Seen", "Store",
           "UPLINK_PIN", "UPLINK_TXN", "WriteFailed", "table_of"]
