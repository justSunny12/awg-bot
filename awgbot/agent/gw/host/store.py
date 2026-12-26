"""store.py — хранилище модуля gw.host: ключи состояния `st_gw_host`.

- `seen` — факты последнего такта (`Seen`: линк, аплинк, юнит); ключ-счётчик: момент снятия и счётчики линка
  меняются каждым тактом, и такты, будимые коммитом модуля, крутились бы с монитором вхолостую;
- `conf_seen` — выжимка того, что читают такты, будимые коммитом модуля (`gw.channel.watch`): штамп и отпечаток
  стоящего конфига линка (`Plumbing.contract`, `.link_print`) и порт канала из строк юнита того же обхода
  (`Env.channel_port`; строки ещё ни разу не прочитаны — поля нет). Ключ-данные: пишется вместе с `seen` и только
  при смене выжимки, так что коммит «данные» бывает лишь тогда, когда сторожу канала есть что увидеть; сторож
  её и читает (`conf_seen()` договора), чтобы не ходить к службе хоста за строками юнита каждым тактом;
- `alive` — живость линка для `peers.alive` (`Alive`): итог и момент последнего замера, «линк лежит с»;
- `month`, `month_got` — месячный счёт линка (накопитель `month.py`) и месяц, цифры которого уже продолжены
  блоком копии с сервера;
- `issued_at` — метка выпуска применённого (момент);
- `uplink_txn` (секрет) — журнал транзакции аплинка: интерфейс, прежние ключи признания, отметка «откат отложен»;
  пишется до первого изменения на хосте и стирается, только когда откат исполнен или отказал по существу; запись и
  уборка журнала, не прошедшие в базу, — `WriteFailed` (вызывающий решает, что делать с хостом);
- `owed` — долг перевыставления (момент постановки): транзакция env + link начала менять хост, а прогон обвязки по
  новым строкам не подтверждён. Ставится до первой записи на хосте (не прошло в базу — `WriteFailed`, транзакция не
  начинается), снимается перевыставлением с исходом «перевыставлено»; живёт в базе, а не в памяти: перезапуск агента
  посреди ожидания apt (обновление) — обычный случай, и после него повтор того же документа ответил бы «без
  изменений» при обвязке, стоящей по прежним строкам.

- `link_txn` (секрет) — журнал постановки конфига линка с сервера: прежний конфиг, прежние строки юнита (если менялись),
  момент. Пишется до постановки, стирается, когда известно, что линк жив или прежнее вернулось; остался (перезапуск
  посреди пробы, исход неизвестен, прежний конфиг не вернулся) — возврат доводит такт: канал к серверу идёт по этому
  же линку, и кроме шлюза чинить его некому.

Все ключи — счётчики установки: в резервную копию не едут.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Callable, ContextManager, Final, Mapping

from awgbot.agent.gw.host.model import ConfSeen, Env, Link, Plumbing, Uplink
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.kernel.state import State, table_of
from awgbot.core.link.model import GwEnvPut
from awgbot.proto import codec
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment, Port

OWNER: Final = "agent.gw.host"
MODULE: Final = "gw.host"
SEEN: Final = "seen"
CONF_SEEN: Final = "conf_seen"
ALIVE: Final = "alive"
MONTH: Final = "month"
MONTH_GOT: Final = "month_got"
ISSUED_AT: Final = "issued_at"
UPLINK_TXN: Final = "uplink_txn"
OWED: Final = "owed"
LINK_TXN: Final = "link_txn"


class WriteFailed(Exception):
    """Запись журнала транзакции аплинка или долга перевыставления не прошла в базу (места на карте нет, база занята
    дольше срока ожидания)."""


@dataclass(frozen=True)
class Seen:
    """Факты последнего такта."""
    link: Link
    uplink: Uplink
    plumbing: Plumbing


@dataclass(frozen=True)
class Alive:
    """Живость линка: `ok` — поднят ли линк по последнему замеру (`None` — не мерили или служба хоста молчала),
    `at` — когда мерили, `down_since` — с какого замера лежит."""
    ok: bool | None = None
    at: Moment | None = None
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
class LinkJournal:
    """Журнал постановки конфига линка: прежний конфиг текстом, прежние строки юнита (`None` — не менялись), когда
    начата."""
    prev: str
    env: GwEnvPut | None
    at: str


class Store:
    def __init__(self, kernel: Kernel, *, strict: bool = False, clock: Clock | None = None) -> None:
        self._kernel: Final = kernel
        self._state: Final = State(kernel, table_of(OWNER), owner=MODULE, strict=strict, clock=clock)

    def tx(self, *, immediate: bool = False) -> ContextManager[object]:
        return self._kernel.tx(owner=MODULE, immediate=immediate)

    def snapshot(self) -> ContextManager[None]:
        return self._kernel.snapshot()

    # ── факты такта ─────────────────────────────────────────────────────────
    def seen(self) -> Seen | None:
        """Факты последнего такта; такта не было или запись не разбирается — `None`."""
        raw = self._state.parsed(SEEN)
        if raw is None:
            return None
        try:
            got = codec.decode(Seen, raw, stored=True)
        except (ApiError, ValueError, TypeError, KeyError):
            return None
        return got if isinstance(got, Seen) else None

    def seen_put(self, seen: Seen, *, env: Env | None = None) -> None:
        """Факты такта и их выжимку `conf_seen` (см. шапку); `env` — строки юнита того же обхода, `None` — не
        прочитаны: порт канала в выжимке остаётся прежним (не узнать — не «порт сменился»)."""
        self._state.put(SEEN, json.dumps(codec.encode(Seen, seen), ensure_ascii=False, sort_keys=True),
                        skip_same=True)
        was = self._state.parsed(CONF_SEEN)
        doc: dict[str, object] = {"contract": seen.plumbing.contract, "link_print": seen.plumbing.link_print}
        if env is not None:
            doc["channel_port"] = None if env.channel_port is None else int(env.channel_port)
        elif isinstance(was, dict) and "channel_port" in was:
            doc["channel_port"] = was["channel_port"]
        if doc != was:                                  # уже прочитано: второго чтения у `skip_same` не нужно
            self._state.put(CONF_SEEN, json.dumps(doc, sort_keys=True))

    def conf_seen(self) -> ConfSeen:
        """Выжимка `conf_seen` (см. шапку); записи нет — всё «не узнать». Поле не по форме — «не узнать» у него:
        порт, который не разобрать, — не «порт не назван» (тот повёл бы сессию на порт по умолчанию)."""
        raw = self._state.parsed(CONF_SEEN)
        doc = raw if isinstance(raw, dict) else {}

        def text(name: str) -> str | None:
            v = doc.get(name)
            return v if isinstance(v, str) else None
        port = doc.get("channel_port")
        known = port if isinstance(port, int) and not isinstance(port, bool) else None
        read = "channel_port" in doc and (port is None or known is not None)
        return ConfSeen(contract=text("contract"), link_print=text("link_print"),
                        channel_port=None if known is None else Port(known), port_read=read)

    def seen_change(self, change: Callable[[Seen], Seen]) -> None:
        """Поправить факты последнего такта одной транзакцией (чтение и запись — без такта между ними); такта не
        было — ничего. Не прошло в базу — `WriteFailed`."""
        try:
            # замок записи с первой строки: иначе чтение идёт вне транзакции базы, и такт другого потока успел бы
            # записать свежие факты между чтением и записью — их затёр бы прошлый замер с поправленным отпечатком
            with self.tx(immediate=True):
                got = self.seen()
                if got is not None:
                    self.seen_put(change(got))
        except (sqlite3.Error, WriteBusy) as e:     # текст — базы, а не слова ядра
            raise WriteFailed(str(e.__cause__ or e)) from e

    # ── живость линка ───────────────────────────────────────────────────────
    def alive(self) -> Alive:
        """Живость линка; записи нет или она не разбирается — «не мерили» (все поля `None`)."""
        raw = self._state.parsed(ALIVE)
        if raw is None:
            return Alive()
        try:
            got = codec.decode(Alive, raw, stored=True)
        except (ApiError, ValueError, TypeError, KeyError):
            return Alive()
        return got if isinstance(got, Alive) else Alive()

    def alive_put(self, alive: Alive) -> None:
        self._state.put(ALIVE, json.dumps(codec.encode(Alive, alive), ensure_ascii=False, sort_keys=True),
                        skip_same=True)

    # ── месячный счёт ───────────────────────────────────────────────────────
    def month(self) -> dict[str, object]:
        raw = self._state.parsed(MONTH)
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
        raw = self._state.parsed(UPLINK_TXN)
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
        except (sqlite3.Error, WriteBusy) as e:     # текст — базы, а не слова ядра: `detail` доходит до человека
            raise WriteFailed(str(e.__cause__ or e)) from e

    def journal_drop(self) -> None:
        """Убрать журнал; не прошло в базу — `WriteFailed`."""
        try:
            self._state.delete(UPLINK_TXN)
        except (sqlite3.Error, WriteBusy) as e:     # текст — базы, а не слова ядра: `detail` доходит до человека
            raise WriteFailed(str(e.__cause__ or e)) from e

    # ── журнал постановки конфига линка ─────────────────────────────────────
    def link_journal(self) -> LinkJournal | None:
        """Журнал; нет или не разбирается (возвращать нечего) — `None`."""
        raw = self._state.parsed(LINK_TXN)
        prev = raw.get("prev") if isinstance(raw, dict) else None
        if not isinstance(raw, dict) or not isinstance(prev, str) or not prev:
            return None
        try:
            env = None if raw.get("env") is None else codec.decode(GwEnvPut, raw["env"])
        except (ApiError, ValueError, TypeError, KeyError):
            return None                                     # строки юнита и конфиг линка порознь не вернуть
        return LinkJournal(prev=prev, env=env if isinstance(env, GwEnvPut) else None, at=str(raw.get("at") or ""))

    def link_journal_put(self, j: LinkJournal) -> None:
        """Записать журнал; не прошло в базу — `WriteFailed` (хост ещё не тронут)."""
        try:
            env = None if j.env is None else codec.encode(GwEnvPut, j.env)
            self._state.put(LINK_TXN, json.dumps({"prev": j.prev, "env": env, "at": j.at}, ensure_ascii=False,
                                                 sort_keys=True))
        except (sqlite3.Error, WriteBusy) as e:
            raise WriteFailed(str(e.__cause__ or e)) from e

    def link_journal_drop(self) -> None:
        """Убрать журнал; не прошло в базу — `WriteFailed`."""
        try:
            self._state.delete(LINK_TXN)
        except (sqlite3.Error, WriteBusy) as e:
            raise WriteFailed(str(e.__cause__ or e)) from e

    # ── долг перевыставления ────────────────────────────────────────────────
    def owed(self) -> bool:
        return self._state.has(OWED)

    def owed_put(self, at: Moment) -> None:
        """Поставить долг; не прошло в базу — `WriteFailed`."""
        try:
            self._state.put(OWED, str(at))
        except (sqlite3.Error, WriteBusy) as e:     # текст — базы, а не слова ядра: `detail` доходит до человека
            raise WriteFailed(str(e.__cause__ or e)) from e

    def owed_drop(self) -> None:
        """Снять долг; не прошло в базу — `WriteFailed`."""
        try:
            self._state.delete(OWED)
        except (sqlite3.Error, WriteBusy) as e:
            raise WriteFailed(str(e.__cause__ or e)) from e


__all__ = ["ALIVE", "Alive", "CONF_SEEN", "ISSUED_AT", "Journal", "LINK_TXN", "LinkJournal", "MODULE", "MONTH", "MONTH_GOT", "OWED", "OWNER", "SEEN", "Seen",
           "Store", "UPLINK_TXN", "WriteFailed"]
