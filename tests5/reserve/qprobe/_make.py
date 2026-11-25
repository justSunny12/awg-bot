"""_make.py — стенд стороны зондов кворума: сборка `build_probes` над временной базой.

Состояние — настоящий `State` таблицы `st_reserve` (основа — стенд `pair_keys`); строка пары, сессия, `peers`, сторона
хоста, сторона лидера, адреса серверов и взгляд своего голосующего — подставные по договорам. За подставными `peers` и
стороной хоста стоит мир стенда: адреса и пиры основного интерфейса (`if_addrs`, `live`), пространство зондов и его
интерфейсы (`ns`, `up`); вызовы пишутся в `plog` / `hlog` до исхода — сорвавшиеся тоже. Швы теста: `rig.state` считает
записи стороны и по слову теста отказывает на `put`; `rig.breaks("peers.show")` — вызов соседа бросает, `mends` —
снова отвечает. «Перезапуск» — `rig.restart()`: новая сторона над той же базой и теми же соседями.

`watched(caplog)` — тело общей проверки модулей тестов: после теста ни одна строка журнала не несёт закрытых и общих
ключей записей и слов теста.
"""
from __future__ import annotations

import base64
import json
import logging
import sqlite3
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Iterator, cast, get_args

from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers import model as peers_model
from awgbot.agent.reserve.pair.store import model as store_model
from awgbot.agent.reserve.quorum import probe_record
from awgbot.agent.reserve.quorum.api import QuorumHost
from awgbot.agent.reserve.quorum.probe_build import build_probes
from awgbot.agent.reserve.quorum.probe_model import Addrs, LeadRead, OwnView, ProbeNode, ProbesState
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.wire.pair import st as st_wire
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.core.zone import model as zone_model
from tests5.kit import fake
from tests5.kit.neighbour import fake_call
from tests5.reserve.pair_keys import _make as keys_make

LOGGER = "awgbot.agent.reserve"
KEY = probe_record.KEY
RIGS: list["Rig"] = []

IFACE = "awg0"
USER_CIDR = "10.8.1.1/24"
PORT = 443
OWN = "192.0.2.10"                       # собственный адрес этого сервера
ST_HOST = "203.0.113.5"                  # адрес второй стороны из её `st`
ROW_HOST = "198.51.100.7"                # из строки пары
PEER_IP = "198.51.100.9"                 # разрешённый адрес её записи
SEEN = "203.0.113.50"                    # откуда её видит линк пары
ROLE_B = next((r for r in get_args(store_model.Role) if r != "inviter"), "accepter")
PEER_ACTS = ("drop", "addr_drop", "addr_put", "probe_put")

_pm: Any = peers_model
_zm: Any = zone_model
_sw: Any = st_wire
_qw: Any = words


def key(n: int) -> str:
    return base64.b64encode(bytes([n]) * 32).decode()


SRV_PUB, SRV_PSK = key(0xA1), key(0xA2)
OPTS = (("Jc", "4"), ("H1", "77"))


def host_refused(why: str = "") -> HostRefused:
    refusal: Any = HostRefusal
    return HostRefused(refusal(op="zone.quo_state", code="unavailable", why=why))


def quo(l: str, port: int = 8790) -> Any:
    tm = _sw.TimingDigits(**{f.name: 30 for f in fields(_sw.TimingDigits)})
    return _sw.StQuo(l=l, g=1, members=("a", "b"), active=True, why=(), port=port, tm=tm)


def peer_st(host: str = ST_HOST, quorum: Any = None) -> Any:
    return _sw.St(ready=True, name="Beta", version="5.0.0", gen=2, ports=(51820,), host=host, you="", admin=(),
                  admin_opened=False, gw=True, tg_path=False, out="home", inn="idle", ep="",
                  pkg=_sw.StPkg(gen=0, fp=""), healthy=True, can_return=True, online=0, mem_free=0, quo=quorum)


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


@dataclass
class Rig:
    kernel: Any
    clock: Any
    state: Flaky
    store: Any
    session: Any
    peers: Any
    host: Any
    lead: Any
    addrs: Any
    view: Any
    side: Any = None
    line: str = "a"
    if_addrs: list[str] = field(default_factory=lambda: [USER_CIDR])
    live: dict[str, tuple[str, ...]] = field(default_factory=dict)
    no_main: bool = False
    port: int | None = PORT
    opts: tuple[tuple[str, str], ...] = OPTS
    ns: bool = False
    up: dict[str, Any] = field(default_factory=dict)
    fail: dict[str, BaseException] = field(default_factory=dict)
    up_fail: dict[str, BaseException] = field(default_factory=dict)
    say_out: bool | BaseException = True
    plog: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    hlog: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    said: list[Any] = field(default_factory=list)
    extra: set[str] = field(default_factory=set)
    marks: tuple[int, int, int] = (0, 0, 0)

    @property
    def other(self) -> str:
        return "b" if self.line == "a" else "a"

    # ── мир за подставными соседями ──────────────────────────────────────────
    def _p(self, op: str, **args: Any) -> None:
        self.plog.append((op, args))
        if op in self.fail:
            raise self.fail[op]

    def _h(self, op: str, **args: Any) -> None:
        self.hlog.append((op, args))
        if op in self.fail:
            raise self.fail[op]

    def _ifaces(self) -> list[Any]:
        self._p("ifaces")
        return [] if self.no_main else [_pm.Iface(name=IFACE, role="main", subnet="10.8.1.0/24", port=self.port,
                                                  declared=None)]

    def _params(self, iface: str) -> Any:
        self._p("params", iface=iface)
        return _pm.Params(iface=iface, pub=SRV_PUB, psk=SRV_PSK, port=self.port,
                          opts=tuple(_pm.Opt(key=k, value=v) for k, v in self.opts))

    def _addrs(self, iface: str) -> list[str]:
        self._p("addrs", iface=iface)
        return list(self.if_addrs)

    def _show(self, iface: str) -> list[Any]:
        self._p("show", iface=iface)
        return [_pm.Live(pub=k, endpoint=None, allowed=a, handshake=None, rx=0, tx=0) for k, a in self.live.items()]

    def _drop(self, iface: str, pub: str) -> bool:
        self._p("drop", iface=iface, pub=pub)
        return self.live.pop(pub, None) is not None

    def _addr_put(self, iface: str, cidr: str) -> bool:
        self._p("addr_put", iface=iface, cidr=cidr)
        if cidr in self.if_addrs:
            return False
        self.if_addrs.append(cidr)
        return True

    def _addr_drop(self, iface: str, cidr: str) -> bool:
        self._p("addr_drop", iface=iface, cidr=cidr)
        if cidr not in self.if_addrs:
            return False
        self.if_addrs.remove(cidr)
        return True

    def _probe_put(self, iface: str, pub: str, psk: str, address: str) -> bool:
        self._p("probe_put", iface=iface, pub=pub, psk=psk, address=address)
        if pub in self.live:
            return False
        self.live[pub] = (f"{address}/32",)
        return True

    def _quo_state(self) -> Any:
        self._h("quo_state")
        return _zm.QuoState(ns=self.ns, ifaces=tuple(_zm.QuoIface(name=n, conf=True, up=True, handshake_age=None)
                                                     for n in sorted(self.up)))

    def _quo_up(self, name: str, probe: Any, port: int | None) -> str:
        self._h("quo_up", name=name, probe=probe, port=port)
        if name in self.up_fail:
            raise self.up_fail[name]
        same = self.up.get(name) == (probe, port)
        self.up[name], self.ns = (probe, port), True
        return "same" if same else "up"

    def _quo_down(self, name: str) -> None:
        self._h("quo_down", name=name)
        self.up.pop(name, None)

    def _quo_wipe(self) -> None:
        self._h("quo_wipe")
        self.up.clear()
        self.ns = False

    def _say(self, word: Any) -> bool:
        if isinstance(self.say_out, BaseException):
            raise self.say_out
        if self.say_out:
            self.said.append(word)
        return self.say_out

    # ── мир вокруг ───────────────────────────────────────────────────────────
    def pair(self, line: str = "a") -> None:
        self.line = line
        row: dict[str, Any] = dict(name="Beta", host=ROW_HOST, link=keys_make.LINK, cidr="192.0.2.0/30",
                                   pair_port=51820, peer_port=51821, role="inviter" if line == "a" else ROLE_B,
                                   bot="beta_bot", created=self.clock.moment())
        self.store.reset("peer").answer("peer", store_model.Peer(**row))

    def unpair(self) -> None:
        self.store.reset("peer").answer("peer", None)

    def members(self, *nodes: str, g: int = 1, l: str | None = None) -> None:
        """Предложенный состав; узлы не названы — оба сервера и шлюз слота 1 своей линии."""
        line: Any = l or self.line
        form = MembersForm(l=line, g=g, members=nodes or (self.line, self.other, f"{self.line}1"))
        self.lead.reset("proposed").answer("proposed", form)

    def no_members(self) -> None:
        self.lead.reset("proposed").answer("proposed", None)

    def away(self, on: bool) -> None:
        self.lead.reset("away").answer("away", on)

    def sees(self, view: str | None) -> None:
        self.view.reset().answer(view)

    def you(self, addr: str | None) -> None:
        self.session.reset("you").answer("you", addr)

    def st(self, value: Any) -> None:
        self.session.reset("peer_st").answer("peer_st", value)

    def own_ip(self, addr: str | None) -> None:
        self.addrs.reset("own_ip").answer("own_ip", addr)

    def peer_ip(self, addr: str | None) -> None:
        self.addrs.reset("peer_ip").answer("peer_ip", addr)

    def breaks(self, what: str, error: BaseException | None = None) -> None:
        """Вызов соседа `владелец.операция` (`view` — без операции) с этого места бросает."""
        error = error or RuntimeError("DUMMY")
        owner, _, op = what.partition(".")
        if owner in ("peers", "host"):
            self.fail[op] = error
        elif owner == "session" and op == "say":
            self.say_out = error
        elif owner == "view":
            self.view.reset().raises(error)
        else:
            getattr(self, owner).reset(op).raises(op, error)

    def mends(self, what: str) -> None:
        owner, _, op = what.partition(".")
        if owner in ("peers", "host"):
            self.fail.pop(op, None)
        elif owner == "session" and op == "say":
            self.say_out = True
        elif what == "view":
            self.sees(None)
        elif what == "lead.away":
            self.away(False)
        elif what == "lead.proposed":
            self.members()
        elif what == "addrs.own_ip":
            self.own_ip(OWN)
        elif what == "addrs.peer_ip":
            self.peer_ip(PEER_IP)
        else:
            raise AssertionError(what)

    def shift(self, seconds: float) -> None:
        self.clock.shift(seconds=seconds)

    def restart(self) -> Any:
        state = cast(Any, self.state)
        self.side = build_probes(self.kernel, state, self.session, self.store, self.host, self.peers,
                                 self.clock.clock, self.clock.monotonic, lead=self.lead, addrs=self.addrs,
                                 view=self.view)
        return self.side

    def spoil(self) -> None:
        """Запись на диске не по форме: незнакомое поле."""
        body = json.loads(self.raw() or "{}")
        body["zz"] = 1
        self.state.inner.put(KEY, json.dumps(body))

    def plant(self, rec: ProbesState) -> None:
        """Запись мимо стороны (осталась от прежней пары)."""
        self.state.inner.put(KEY, probe_record.dump(rec))

    def unpaired(self) -> None:
        """Вход `unpaired` — как его зовёт событие `unpair`: внутри транзакции вызывающего."""
        with self.kernel.tx(immediate=True, owner="reserve"):
            self.side.unpaired()

    def word(self, l: str | None = None, g: int = 3, **over: Any) -> Any:
        """Слово `qprobe` второй стороны о её линии: параметры моего зонда к её ответчику."""
        line: Any = self.other
        base = _qw.ProbeParams(addr=qaddrs.node_addr(line, self.line), priv=key(0xC1),
                               opts=(_qw.AwgOpt("Jc", "5"),), peer_pub=key(0xC2), psk=key(0xC3),
                               allowed=qaddrs.responder_addr(line), endpoint=f"{PEER_IP}:51820")
        probe = replace(base, **over)
        self.extra.update(s for s in (probe.priv, probe.psk) if s)
        return _qw.QProbe(l=l or line, g=g, probe=probe)

    # ── чтения стенда ────────────────────────────────────────────────────────
    def raw(self) -> str | None:
        return self.state.get(KEY)

    def rec(self) -> ProbesState:
        rec = probe_record.load(self.raw())
        assert rec is not None
        return rec

    def node(self, name: str) -> ProbeNode:
        return next(n for n in self.rec().nodes if n.node == name)

    def mark(self) -> None:
        """С этого места считать вызовы соседей и слова заново."""
        self.marks = (len(self.plog), len(self.hlog), len(self.said))

    def pops(self, *only: str) -> list[str]:
        return [op for op, _ in self.plog[self.marks[0]:] if not only or op in only]

    def acts(self) -> list[str]:
        return self.pops(*PEER_ACTS)

    def pargs(self, op: str) -> list[dict[str, Any]]:
        return [args for o, args in self.plog[self.marks[0]:] if o == op]

    def hops(self, *only: str) -> list[str]:
        return [op for op, _ in self.hlog[self.marks[1]:] if not only or op in only]

    def hargs(self, op: str) -> list[dict[str, Any]]:
        return [args for o, args in self.hlog[self.marks[1]:] if o == op]

    def words(self) -> list[Any]:
        return self.said[self.marks[2]:]

    def secrets(self) -> set[str]:
        """Закрытые и общие ключи всех записей и слов теста."""
        out = set(self.extra) | {SRV_PSK}
        for raw in self.state.seen:
            rec = probe_record.load(raw)
            assert rec is not None
            for n in rec.nodes:
                out.update((n.priv, n.psk))
            if rec.mine is not None:
                out.update(s for s in (rec.mine.probe.priv, rec.mine.probe.psk) if s)
        for w in self.said:
            out.update(s for s in (w.probe.priv, w.probe.psk) if s)
        return {s for s in out if s}


def codes(caplog: Any) -> list[str]:
    """Коды строк журнала резерва по порядку."""
    return [str(r.args[0]) for r in caplog.records if r.name == LOGGER and isinstance(r.args, tuple) and r.args]


def lines(caplog: Any, code: str) -> list[tuple[Any, ...]]:
    """Аргументы строк журнала с кодом `code`."""
    return [r.args for r in caplog.records
            if r.name == LOGGER and isinstance(r.args, tuple) and r.args and r.args[0] == code]


def watched(caplog: Any) -> Iterator[None]:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    RIGS.clear()
    yield
    text = caplog.text
    assert not [rig for rig in RIGS for s in rig.secrets() if s in text], "секрет в строке журнала"


def make(tmp_path: Path, *, line: str = "a", paired: bool = True) -> Rig:
    """Сервер пары линии `line` с предложенным составом (оба сервера и шлюз слота 1), не в отъезде; записи зондов
    ещё нет, на основном интерфейсе — только адрес подсети пользователей."""
    base = keys_make.make(tmp_path, name="qprobe.db")
    session, peers, host = fake(Session), fake(peers_api.Api), fake(QuorumHost)
    rig = Rig(kernel=base.kernel, clock=base.clock, state=Flaky(base.state), store=base.store, session=session,
              peers=peers, host=host, lead=fake(LeadRead), addrs=fake(Addrs), view=fake_call(OwnView))
    for op in ("ifaces", "params", "addrs", "show", "drop", "addr_put", "addr_drop", "probe_put"):
        peers.answer_with(op, getattr(rig, f"_{op}"))
    for op in ("quo_state", "quo_up", "quo_down", "quo_wipe"):
        host.answer_with(op, getattr(rig, f"_{op}"))
    session.answer_with("say", rig._say)
    rig.line = line
    rig.st(peer_st())
    rig.you(None)
    rig.own_ip(OWN)
    rig.peer_ip(PEER_IP)
    rig.sees(None)
    rig.away(False)
    rig.members()
    if paired:
        rig.pair(line)
    else:
        rig.unpair()
    rig.restart()
    RIGS.append(rig)
    return rig


__all__ = ["IFACE", "KEY", "LOGGER", "OPTS", "OWN", "PEER_IP", "PORT", "RIGS", "ROW_HOST", "Rig", "SEEN", "SRV_PSK",
           "SRV_PUB", "ST_HOST", "USER_CIDR", "codes", "host_refused", "key", "lines", "make", "peer_st", "quo",
           "watched"]
