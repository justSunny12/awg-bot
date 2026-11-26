"""cand_facts.py — снимок фактов автомата `quorum_cand` у сервера (`cand_table.CandReader`).

Снимок собирается в транзакции перехода: проекции соседних автоматов и своя строка — курсором вызывающего;
соседи-службы и швы (`cand_needs`) зовутся как есть, без курсора. Часть снимка, которой хватает сверке машины
кандидата (`CandCore`: пара и линии, её состав, её слово о кворуме, свои цифры, сессия и приём), собирается без
соседей-служб и швов: её зовут из чужих транзакций, и лишний вызов соседа там — лишний замок.

Пары нет — соседи-службы не зовутся вовсе: спрашивать о второй стороне некого, а память о слепоте своего зонда
снимается. Свои цифры — те же настройки, что у лидера своей линии (`lead_facts.own_timing`): с цифрами её лидера
сверяются одиннадцать цифр, порт ответчика у линий свой.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.quorum.model import Members, Off, Timing
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.views import InView, PeerAdminView, SessionView
from awgbot.agent.reserve.model import ASK_S
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum.cand_blind import OwnEye
from awgbot.agent.reserve.quorum.cand_model import CandData, CandFacts
from awgbot.agent.reserve.quorum.cand_needs import AdminOpened, CandMem, PeerKeysRead, PkgRead
from awgbot.agent.reserve.quorum.cand_table import KEY
from awgbot.agent.reserve.quorum.cand_win import ZONE_FREE
from awgbot.agent.reserve.quorum.lead_facts import own_timing
from awgbot.agent.reserve.quorum.lead_needs import ServerName
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.reserve.take.api import Take
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.nodes import Side, other_side


@dataclass(frozen=True)
class CandCore:
    """Снимок без вопросов соседям-службам и швам: строка автомата, пара, линия второй стороны (`side`) и своя
    (`mine`), её действующий состав, её слово о кворуме из `st`, свои цифры, сессия пары и приём."""
    d: CandData
    paired: bool
    side: Side | None
    mine: Side | None
    members: Members | None
    quo: StQuo | None
    own: Timing
    ses: SessionView
    inn: InView


def off_of(c: CandCore) -> tuple[Off, ...]:
    """Почему её кворум не включён: свои причины, затем названные ею; одна причина — один раз, на первом месте."""
    found: list[Off] = []
    if c.quo is not None and Timing.of(c.quo.tm).digits() != c.own.digits():
        found.append(Off("timing"))                      # без правила: связка её цифр цела, расходятся они с моими
    if c.ses.line_peer:
        found.append(Off("release"))
    if c.quo is not None:
        for word in c.quo.why:
            off = Off.parse(word)
            if off is not None:                          # слово новее моего словаря — не причина отказа снимку
                found.append(off)
    out: list[Off] = []
    for off in found:
        if off not in out:
            out.append(off)
    return tuple(out)


def voters_of(members: Members | None, side: Side) -> int:
    """Сколько голосующих о её сервере в её действующем составе; состава нет либо её буквы в нём нет — 0: счёта по
    такому составу нет."""
    if members is None:
        return 0
    try:
        return members.v(side)
    except ValueError:
        return 0


class CandReader:
    def __init__(self, engine: Engine, session: Session, store: PairStore, take: Take, settings: Conf, *,
                 name: ServerName, eye: OwnEye, mem: CandMem, pkeys: PeerKeysRead, pkg: PkgRead,
                 admin_open: AdminOpened) -> None:
        self._engine: Final = engine
        self._session: Final = session
        self._store: Final = store
        self._take: Final = take
        self._settings: Final = settings
        self._name: Final = name
        self._eye: Final = eye
        self._mem: Final = mem
        self._pkeys: Final = pkeys
        self._pkg: Final = pkg
        self._admin_open: Final = admin_open

    def core(self, cur: sqlite3.Cursor) -> CandCore:
        view = self._engine.view
        d = self._engine.row(KEY, cur=cur).data
        assert isinstance(d, CandData)
        ses, inn = view(SessionView, cur=cur), view(InView, cur=cur)
        peer = self._store.peer(cur)
        mine: Side | None = None
        if peer is not None:
            mine = "a" if peer.role == "inviter" else "b"
        st = ses.peer_st
        return CandCore(d=d, paired=mine is not None, side=other_side(mine) if mine is not None else None, mine=mine,
                        members=Members(d.peer) if d.peer is not None else None,
                        quo=st.quo if st is not None else None, own=own_timing(self._settings), ses=ses, inn=inn)

    def facts(self, cur: sqlite3.Cursor) -> CandFacts:
        c = self.core(cur)
        side, mine = c.side, c.mine
        if side is None or mine is None:
            self._eye.look(None, hosting=False, up_s=c.own.up_s)
            return CandFacts(paired=False, side=None, members=None, active=False, off=(), timing=None, me_in=False,
                             v=0, inn=c.inn, block=None, code_block=None, own="new", blind=False, peer_alive=False,
                             down_since=None, exists=self._mem.exists(), me=self._name())
        members, quo, st = c.members, c.quo, c.ses.peer_st
        v = voters_of(members, side)
        look = self._eye.look(side, hosting=c.inn.state not in ZONE_FREE, up_s=c.own.up_s)
        admin = self._engine.view(PeerAdminView, cur=cur)
        pkg = self._pkg()
        return CandFacts(
            paired=True, side=side, members=members, active=quo.active if quo is not None else False, off=off_of(c),
            timing=Timing.of(quo.tm, quo.port) if quo is not None else None,
            me_in=members is not None and mine in members.form.members, v=v, inn=c.inn,
            block=self._take.block(), code_block=self._take.block("code"), own=look.view, blind=look.blind,
            peer_alive=bool(self._session.alive()), down_since=c.ses.down_since,
            exists=self._mem.exists(), me=self._name(),
            peer=st.name if st is not None and st.name else self._store.peer_name(), session_up=c.ses.up,
            own_e=look.epoch, st_g=quo.g if quo is not None else 0, ask_s=self._settings.get(ASK_S),
            peer_leaving=st is not None and st.out == "leaving", peer_admin=admin.named, same_admin=admin.same,
            peer_admin_open=bool(self._admin_open()), own_since=look.since, gw_sees=self._mem.gw_sees(),
            pq=self._pkeys.info(pkg), pkg=pkg is not None, gw_live=self._mem.gw_live())


__all__ = ["CandCore", "CandReader", "off_of", "voters_of"]
