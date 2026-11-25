"""_make.py — стенд стороны ключей кворума: сборка `build_qk` над временной базой.

Состояние — настоящий `State` таблицы `st_reserve`, ключи пары — настоящие над той же базой (стенд `pair_keys`),
первое поколение заведено. Строка пары, сессия и слоты — `fake(Протокол)`; движок — подставной: запоминает
исполнителей. Швы теста: `rig.state` считает записи стороны и по слову теста отказывает на `put`; `rig.keys` прячет
ящик кода (`no_box`) или отказывает на нём (`box_error`); `rig.broken` — слоты, чей `channel_touch` бросает.
«Перезапуск» — `rig.restart()`: новая сторона над той же базой и теми же соседями.

`watched(caplog)` — тело общей проверки модулей тестов: после теста ни одна строка журнала не несёт секретов стендов
(точки, ящики, отпечаток отданной точки).
"""
from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, cast

from awgbot.agent.quorum.model import threshold
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X, KeysError
from awgbot.agent.reserve.pair.store.model import Peer
from awgbot.agent.reserve.quorum import qk_record
from awgbot.agent.reserve.quorum.model import EV_QKEYS, Holder, QKeysDone, QKeysDrop, QKeysState, QKeysSync
from awgbot.agent.reserve.quorum.qk_build import build_qk
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api
from awgbot.agent.wire.gwchan.snapshot import QuoSnap
from awgbot.agent.wire.quorum.words import QKeys, QKeysOk
from tests5.kit import fake
from tests5.reserve.pair_keys import _make as keys_make

LOGGER = "awgbot.agent.reserve"
KEY = qk_record.KEY
RIGS: list["Rig"] = []


class Flaky:
    """Шов состояния стороны: считает её записи, помнит записанное и по слову теста отказывает на `put`."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.fail_put = False
        self.writes = 0
        self.seen: list[str] = []

    def get(self, key: str) -> str | None:
        value: str | None = self.inner.get(key)
        return value

    def put(self, key: str, value: str, **kw: Any) -> bool:
        if self.fail_put:
            raise sqlite3.OperationalError("DUMMY")
        self.writes += 1
        self.seen.append(value)
        return bool(self.inner.put(key, value, **kw))

    def delete(self, key: str) -> None:
        self.writes += 1
        self.inner.delete(key)


class KeysSeam:
    """Ключи пары для стороны: ящик кода по слову теста пропадает или отказывает."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.no_box = False
        self.box_error = False

    def code_box(self) -> Any:
        if self.box_error:
            raise KeysError("link")
        return None if self.no_box else self.inner.code_box()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


class EngineStub:
    def __init__(self) -> None:
        self.executors: list[tuple[type, Callable[[object, str], Any]]] = []

    def executor(self, kind: type, run: Callable[[object, str], Any]) -> None:
        self.executors.append((kind, run))


@dataclass
class Rig:
    kernel: Any
    clock: Any
    state: Flaky
    keys: Any
    store: Any
    session: Any
    slots: Any
    engine: EngineStub
    side: Any = None
    line: str = "a"
    n: int = 0
    last_key: str = ""
    broken: set[int] = field(default_factory=set)
    pgs: list[str] = field(default_factory=list)

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def pair(self, role: str = "inviter") -> None:
        self.line = "a" if role == "inviter" else "b"
        row: dict[str, Any] = dict(name="Beta", host="198.51.100.7", link=keys_make.LINK, cidr="192.0.2.0/30",
                                   pair_port=51820, peer_port=51821, role=role, bot="beta_bot",
                                   created=self.clock.moment())
        self.store.reset("peer").answer("peer", Peer(**row))

    def unpair(self) -> None:
        self.store.reset("peer").answer("peer", None)

    def say(self, outcome: bool | BaseException) -> None:
        """Исход `session.say` на следующие вызовы."""
        self.session.reset("say")
        if isinstance(outcome, BaseException):
            self.session.raises("say", outcome)
        else:
            self.session.answer("say", outcome)

    def _touch(self, slot: int | None = None) -> None:
        if slot in self.broken:
            raise RuntimeError("DUMMY")

    def renew(self) -> None:
        self.keys.renew("renewed", code=False)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    def restart(self) -> Any:
        engine, state = cast(Any, self.engine), cast(Any, self.state)
        self.side = build_qk(engine, self.kernel, state, self.keys, self.session, self.store, self.slots,
                             self.clock.clock, self.clock.monotonic)
        return self.side

    def spoil(self) -> None:
        """Запись на диске не по форме: незнакомое поле."""
        body = json.loads(self.raw() or "{}")
        body["zz"] = 1
        self.state.inner.put(KEY, json.dumps(body))

    # ── шаги ─────────────────────────────────────────────────────────────────
    def execute(self, op: object, key: str | None = None) -> QKeysDone:
        if key is None:
            self.n += 1
            key = f"quorum_lead:e1:{self.n}:0"
        self.last_key = key
        ev = self.side.execute(op, key)
        assert ev.kind == EV_QKEYS and isinstance(ev.body, QKeysDone)
        return ev.body

    def sync(self, *slots: int, t: int | None = None, key: str | None = None) -> QKeysDone:
        """Многочлен, какой просит правило автомата для этих слотов."""
        xs = (RESERVE_X, *(s + GATEWAY_X0 for s in slots))
        return self.execute(QKeysSync(t=threshold(len(xs)) if t is None else t, xs=xs), key)

    def drop(self, key: str | None = None) -> QKeysDone:
        return self.execute(QKeysDrop(), key)

    def ok_word(self) -> QKeysOk:
        """Слово `qkeys_ok`, каким второй сервер подтверждает нынешнее слово `qkeys`."""
        box, rec = self.keys.inner.code_box(), self.rec()
        poly = rec is not None and rec.t > 0 and rec.m_gen == box.gen
        line: Any = self.line
        return QKeysOk(l=line, m_gen=box.gen, c_gen=self.keys.info().code, mf=box.mf,
                       q_gen=rec.q_gen if poly and rec else None, qf=rec.qf if poly and rec else None)

    def snap(self, slot: int, *, q: int | None = None, qf: str | None = None, pg: str = "") -> None:
        """Блок `quo` снимка шлюза; номер и отпечаток не названы — нынешнего многочлена."""
        rec = self.rec()
        if pg:
            self.pgs.append(pg)
        self.side.gw_snap(slot, QuoSnap(w="see", since="", g=1, e=1, q=(rec.q_gen if rec else 0) if q is None else q,
                                        qf=(rec.qf if rec else "") if qf is None else qf, pg=pg))

    # ── чтения стенда ────────────────────────────────────────────────────────
    def raw(self) -> str | None:
        return self.state.get(KEY)

    def rec(self) -> QKeysState | None:
        return qk_record.load(self.raw())

    def holder(self, x: int) -> Holder:
        rec = self.rec()
        assert rec is not None
        return next(h for h in rec.holders if h.x == x)

    def touched(self) -> list[int]:
        return [c["slot"] for c in self.slots.calls_of("channel_touch")]

    def words(self) -> list[QKeys]:
        return [c["word"] for c in self.session.calls_of("say")]

    def secrets(self) -> set[str]:
        """Точки и ящики всех записей и слов теста и отпечатки отданных точек."""
        out = set(self.pgs)
        for raw in self.state.seen:
            rec = qk_record.load(raw)
            assert rec is not None
            out.add(rec.box)
            out.update(y for _, y in rec.points)
        for w in self.words():
            out.update(v for v in (w.cy, w.cbox, w.y, w.qbox) if v)
        return {s for s in out if s}


def codes(caplog: Any) -> list[str]:
    """Коды строк журнала стороны по порядку."""
    return [str(r.args[0]) for r in caplog.records
            if r.name == LOGGER and isinstance(r.args, tuple) and r.args and str(r.args[0]).startswith("qkeys_")]


def watched(caplog: Any) -> Iterator[None]:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    RIGS.clear()
    yield
    text = caplog.text
    assert not [rig for rig in RIGS for s in rig.secrets() if s in text], "секрет в строке журнала"


def make(tmp_path: Path, *, role: str = "inviter", paired: bool = True, keys: bool = True) -> Rig:
    """Сервер пары (пригласивший — линия `a`) с ключами первого поколения; записи ключа кворума ещё нет."""
    base = keys_make.make(tmp_path, name="qkeys.db")
    if keys:
        base.init()
    session, slots = fake(Session), fake(slots_api.Api)
    session.answer("say", True)
    rig = Rig(kernel=base.kernel, clock=base.clock, state=Flaky(base.state), keys=KeysSeam(base.keys),
              store=base.store, session=session, slots=slots, engine=EngineStub())
    slots.answer_with("channel_touch", rig._touch)
    if paired:
        rig.pair(role)
    else:
        rig.unpair()
    rig.restart()
    RIGS.append(rig)
    return rig


__all__ = ["KEY", "LOGGER", "RIGS", "Rig", "codes", "make", "watched"]
