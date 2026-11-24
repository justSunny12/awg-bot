"""facts.py — снимок фактов автомата `pair` в транзакции перехода: `PairFacts` договора и то, что таблице нужно сверх
него (момент «сейчас», какие автоматы зарегистрированы, готовые слова сопряжения из памяти процесса, сроки).

Слова сопряжения `pair_eph` и `pair_admin` собираются здесь, а не в таблице: им нужна память процесса (разовый ключ,
ключ сопряжения), а таблица — чистые функции. В действие `PairSay` ложится только открытый разовый ключ либо конверт
под ключом сопряжения; сам ключ живёт в памяти процесса. Слова `pair_ok` в снимке нет: в его конверте ключи линка, его
собирает и отдаёт исполнитель выпуска ключей (`linkacts`). Чтения соседей, без которых переход не решить (строка пары,
сессия, ход), отказывают громко; необязательные части (слова, направления, линия базы) при отказе — пусто и строка
журнала.
"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Final, TypeVar, cast

from awgbot.agent.identity.model import Participant
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Due
from awgbot.agent.reserve.fsm.views import BackView, InView, JrnView, OutView, SessionView
from awgbot.agent.reserve.model import PAIR_PORT, READY
from awgbot.agent.reserve.pair.compat.api import Compat
from awgbot.agent.reserve.pair.memory import Live, Memory
from awgbot.agent.reserve.pair.model import CONFIRM_S, PairData, PairFacts
from awgbot.agent.reserve.pair.needs import BaseLine, Configs, Identity, Slots, Telegram
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.res.model import Direction
from awgbot.agent.wire import ident, sas
from awgbot.agent.wire.pair.pairing import PairAdminBox, pack_pair_admin
from awgbot.agent.wire.pair.words import AwgParam, PairAdmin, PairEph
from awgbot.core.link.model import Obf
from awgbot.proto.release import LINE, VERSION
from awgbot.proto.types import Moment, Port

log = logging.getLogger("awgbot.agent.reserve")

W = TypeVar("W")
# закрытие приглашения ждёт снятия линка (и слова второй стороне), а удаление пары — снятия линка не дольше: затем
# линк снимается снова
CLOSE_S: Final = 30
OBF_KEYS: Final = ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4")
NO_SESSION: Final = SessionView(up=False, since=None, down_since=None, peer_st=None, peer_st_at=None, peer_version="",
                                line_peer="")
UNREAD: Final = Direction(ok=False, why="version_unread")


@dataclass(frozen=True)
class Me:
    """Что сервер говорит о себе в `pair_hello` и `pair_eph`."""
    name: str
    gen: int
    ports: tuple[int, ...]
    bot: str
    gw: bool


@dataclass(frozen=True)
class Facts:
    """Снимок фактов перехода: `base` — `PairFacts` договора; `now` — момент; `near` — зарегистрированные автоматы;
    `sid` — сессия сопряжения памяти; `code` — код в памяти есть; `eph_print` — отпечаток разового ключа второй
    стороны; `eph`, `admin` — готовые слова сопряжения (нет — `None`); `base_line` — линия своей базы (при паре);
    `close_due` — срок закрытия; `zone` — подсказка вызывающего «зона второй стороны занята»; `port` — свой порт
    линка пары; `addr` — адрес, с которого ядро видит вторую сторону линка приглашения на этом `pair_hello` (не
    узнать — пусто)."""
    base: PairFacts
    now: Moment
    near: frozenset[str]
    sid: str
    code: bool
    eph_print: str
    eph: PairEph | None
    admin: PairAdmin | None
    base_line: str
    close_due: Due
    zone: bool
    port: Port
    addr: str


def own_descriptor(identity: Identity) -> list[ident.Entry]:
    """Свой администратор описателем: его привязки Telegram, основная первой, не больше `ident.MAX`; короткое имя не
    по форме — запись без него. Администратора нет — пусто."""
    return descriptor_of(identity.admin())


def descriptor_of(who: Participant | None) -> list[ident.Entry]:
    out: list[ident.Entry] = []
    if who is None:
        return out
    for b in who.bindings:
        if b.provider != ident.PROVIDER or len(out) >= ident.MAX:
            continue
        bare = {"p": ident.PROVIDER, "s": str(b.subject)}
        for one in (({**bare, "h": str(b.handle)},) if b.handle else ()) + (bare,):
            try:
                out.extend(ident.check_descriptor([one]))
                break
            except ident.IdWireError:
                continue
    return out


def tg_ready(identity: Identity, telegram: Telegram) -> bool:
    """Telegram этого сервера настроен: адаптер включён и у администратора есть привязка Telegram."""
    if not telegram.adapter().on:
        return False
    admin = identity.admin()
    return admin is not None and any(b.provider == ident.PROVIDER for b in admin.bindings)


def awg_params(obf: Obf) -> tuple[AwgParam, ...]:
    return tuple(AwgParam(key=k, value=str(getattr(obf, k))) for k in OBF_KEYS)


class Reader:
    """Сборщик снимка фактов автомата `pair` (`MachineSpec.facts`)."""

    def __init__(self, engine: Engine, store: PairStore, compat: Compat, settings: Conf, configs: Configs,
                 telegram: Telegram, identity: Identity, slots: Slots, base_line: BaseLine | None, memory: Memory,
                 clock: Clock) -> None:
        self._engine, self._store, self._compat, self._settings = engine, store, compat, settings
        self._configs, self._telegram, self._identity, self._slots = configs, telegram, identity, slots
        self._base_line, self._mem, self._clock = base_line, memory, clock

    # ── свои части ───────────────────────────────────────────────────────────
    def me(self) -> Me:
        mine = self._compat.mine(None)
        return Me(name=str(self._configs.server_name()), gen=int(mine.gen), ports=tuple(int(p) for p in mine.ports),
                  bot=str(self._telegram.adapter().handle or "").lstrip("@"), gw=self.gw())

    def gw(self) -> bool:
        return any(s.usable for s in self._slots.list())

    def line(self) -> str:
        if self._base_line is None:
            return ""
        try:
            return str(self._base_line.line() or "")
        except Exception as e:                            # noqa: BLE001 — не узнать: сверки «одна база» нет
            log.info("резерв: линия своей базы не прочитана: %s", e)
            return ""

    def passed(self, at: str | None, seconds: int = 0) -> bool:
        if not at:
            return False
        try:
            return self._clock.parse(at) + timedelta(seconds=seconds) <= self._clock.now()
        except ValueError:
            return True                                   # срок, который не прочитать, жизнь не продлевает

    # ── снимок ───────────────────────────────────────────────────────────────
    def __call__(self, cur: sqlite3.Cursor) -> Facts:
        e = self._engine
        row = e.row("pair", cur=cur)
        data = cast(PairData, row.data)
        inv = data.invite
        near = frozenset(r.machine for r in e.rows())
        peer = self._store.peer(cur)
        live = self._mem.of(inv.id) if inv is not None else None
        session = e.view(SessionView, cur=cur) if "session" in near else NO_SESSION
        away = hosting = False
        if "out" in near:
            back = e.view(BackView, cur=cur) if "back" in near else None
            away = e.view(OutView, cur=cur).state != "home" or (
                back is not None and back.state not in ("idle", "relaying", "forced"))
        if "in" in near:
            hosting = e.view(InView, cur=cur).state not in ("idle", "relaying")
        out, inn = self._directions(session) if peer is not None else (UNREAD, UNREAD)
        base = PairFacts(peer=peer, live=live is not None and bool(live.code or live.joining),
                         expired=inv is not None and self._clock.passed(str(inv.expires)),
                         confirm_due=(row.state == "linked" and not data.confirmed
                                      and self.passed(data.linked, CONFIRM_S)),
                         session=session, ready=bool(self._settings.get(READY)),
                         own_host=bool(self._configs.own_host()), gw=self.gw(),
                         tg=tg_ready(self._identity, self._telegram), out=out, inn=inn, away=away, hosting=hosting,
                         jrn=e.view(JrnView, cur=cur).role if "jrn_meta" in near else "holder")
        line = self.line() if row.state == "linked" else ""
        port = Port(int(self._settings.get(PAIR_PORT)))
        return Facts(base=base, now=self._clock.moment(), near=near, sid=live.sid if live else "",
                     code=bool(live and live.code), eph_print=live.eph_print() if live else "",
                     eph=self._word(live, self._eph), admin=self._word(live, self._admin), base_line=line,
                     close_due=e.due(CLOSE_S), zone=self._mem.hint(), port=port,
                     addr=live.addr if live else "")

    def _directions(self, session: SessionView) -> tuple[Direction, Direction]:
        if session.peer_st is None and not session.line_peer:
            return UNREAD, UNREAD
        try:
            mine = self._compat.mine(None)
            peer = self._compat.peer(session.peer_st, session.peer_version, session.line_peer or LINE)
            return self._compat.direction(mine, peer), self._compat.direction(peer, mine)
        except Exception as e:                            # noqa: BLE001 — направления не узнать: отметки не трогаем
            log.info("резерв: направления пары не сосчитаны: %s", e)
            return UNREAD, UNREAD

    # ── слова сопряжения ─────────────────────────────────────────────────────
    @staticmethod
    def _word(live: Live | None, make: Callable[[Live], W | None]) -> W | None:
        if live is None:
            return None
        try:
            return make(live)
        except Exception as e:                            # noqa: BLE001 — слово не собралось: перехода с ним нет
            log.warning("резерв: слово сопряжения не собрано: %s", type(e).__name__)
            return None

    def _eph(self, live: Live) -> PairEph | None:
        if live.role != "inviter" or not live.own_pub:
            return None
        me = self.me()
        return PairEph(eph=live.own_pub.hex(), name=me.name, version=VERSION, line=LINE, gen=me.gen, ports=me.ports,
                       bot=me.bot, gw=me.gw)

    def _admin(self, live: Live) -> PairAdmin | None:
        if live.role != "acceptor" or not live.kp or live.accept is None:
            return None
        box = PairAdminBox(admin=tuple(own_descriptor(self._identity)), self_host=str(self._configs.own_host()))
        return PairAdmin(sealed=sas.seal(live.kp, cast("dict[str, sas.Json]", pack_pair_admin(box))))


__all__ = ["CLOSE_S", "Facts", "Me", "NO_SESSION", "OBF_KEYS", "Reader", "UNREAD", "awg_params",
           "descriptor_of", "own_descriptor", "tg_ready"]
