"""lead_facts.py — снимок фактов автомата `quorum_lead` у сервера (`lead_table.LeadReader`).

Снимок собирается в транзакции перехода: проекции соседних автоматов и своя строка — курсором вызывающего. Часть
снимка, которой хватает машине лидера в памяти и чтениям стороны (`Core`: пара и линия, состав, причины выключения,
цифры, отъезд, журнал), собирается без вопросов сессии, набору обновлений и ящику кода: чтения стороны зовут из чужих
транзакций, и лишний вызов соседа там — лишний замок. Машину лидера факты не читают: её состояние приходит телом
события.

Гостевого экземпляра здесь нет: `guest`, `waiting`, `hook_foreign`, `tail_moved` — всегда ложь.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from awgbot.agent.kernel.conf import Conf
from awgbot.agent.quorum import model as qm
from awgbot.agent.quorum.model import Members, Off, Timing, off_reasons
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.views import BackView, InView, JrnView, OutView, SessionView
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.keys.model import GATEWAY_X0, RESERVE_X
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum.lead_epoch import IDLE
from awgbot.agent.reserve.quorum.lead_needs import Overlaps, QKeysRead, ServerName
from awgbot.agent.reserve.quorum.lead_table import KEY
from awgbot.agent.reserve.quorum.model import LeadData, LeadFacts, QKeysInfo
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import MAX_SLOT, Node, Side, gateway_node, other_side, parse_node
from awgbot.agent.wire.quorum.timing import TimingDigits

# своим шлюзам сказано, что пользователи у второго сервера; пересылка возврата — уже снова дома
GONE: Final = ("pointing", "handing", "confirming", "away")
RELAY_BACK: Final = ("releasing_peer", "relaying")


@dataclass(frozen=True)
class Core:
    """Снимок без вопросов соседям-службам: то, что нужно сверке машины лидера и чтениям стороны."""
    d: LeadData
    paired: bool
    side: Side | None
    members: Members | None
    off: tuple[Off, ...]
    timing: Timing
    q2: bool
    leader: bool
    out: OutView
    busy: bool
    jrn: JrnView
    ses: SessionView
    keys_confirmed: bool
    qk: QKeysInfo | None
    gw_names: tuple[tuple[int, str], ...] = ()


def _poly(qk: QKeysInfo | None) -> bool:
    return qk is not None and qk.t > 0


def _peer_idle(d: LeadData, ses: SessionView) -> bool:
    """Слово приёма `idle` в `st`, пришедшем позже принятия эпохи; `st` той же секунды могло прийти и раньше
    принятия — не в счёт (следующее `st` скажет то же)."""
    got, st, at = d.adopted, ses.peer_st, ses.peer_st_at
    if got is None or st is None or at is None or ses.line_peer:
        return False
    return st.inn == IDLE and datetime.fromisoformat(at) > datetime.fromisoformat(got.at)


def own_timing(settings: Conf) -> Timing:
    """Цифры кворума этого сервера по настройкам: ими считает лидер своей линии, с ними же кандидат сверяет цифры
    лидера второй линии."""
    get = settings.get
    digits = TimingDigits(
        probe_seconds=get(qm.PROBE_S), yes_window_seconds=get(qm.YES_WINDOW_S), down_seconds=get(qm.DOWN_S),
        up_seconds=get(qm.UP_S), unfence_seconds=get(qm.UNFENCE_S), ask_repeat_seconds=get(qm.ASK_REPEAT_S),
        vote_seconds=get(qm.VOTE_S), pledge_seconds=get(qm.PLEDGE_S), pause_seconds=get(qm.PAUSE_S),
        tie_seconds=get(qm.TIE_S), tie_clear_seconds=get(qm.TIE_CLEAR_S))
    return Timing.of(digits, get(qm.PORT))


def side_of(store: PairStore, cur: sqlite3.Cursor | None = None) -> Side | None:
    """Своя линия по строке пары: пригласивший — `a`, принявший — `b`; пары нет — `None`."""
    peer = store.peer(cur)
    if peer is None:
        return None
    return "a" if peer.role == "inviter" else "b"


class Reader:
    def __init__(self, engine: Engine, keys: Keys, session: Session, store: PairStore, slots: slots_api.Api,
                 updates: updates_api.Api, settings: Conf, *, qkeys: QKeysRead, overlaps: Overlaps,
                 name: ServerName) -> None:
        self._engine: Final = engine
        self._keys: Final = keys
        self._session: Final = session
        self._store: Final = store
        self._slots: Final = slots
        self._updates: Final = updates
        self._settings: Final = settings
        self._qkeys: Final = qkeys
        self._overlaps: Final = overlaps
        self._name: Final = name

    def side(self, cur: sqlite3.Cursor | None = None) -> Side | None:
        return side_of(self._store, cur)

    def timing(self) -> Timing:
        return own_timing(self._settings)

    def _members(self, side: Side, d: LeadData) -> tuple[Members, tuple[int, ...], tuple[tuple[int, str], ...]]:
        """Состав по фактам, слоты, которым имени узла нет (выше предела адресного плана зондов), и имена шлюзов
        состава по строкам слотов."""
        gateways: list[Node] = []
        big: list[int] = []
        names: list[tuple[int, str]] = []
        for n, name in sorted((int(s.id), str(s.name)) for s in self._slots.list() if s.usable):
            if n > MAX_SLOT:
                big.append(n)
            else:
                gateways.append(gateway_node(side, n))
                names.append((n, name))
        g = d.mine.g if d.mine is not None else 1
        return Members(MembersForm(side, g, (side, other_side(side), *gateways))), tuple(big), tuple(names)

    def _fit(self, side: Side | None, members: Members | None, qk: QKeysInfo | None) -> bool:
        if side is None or members is None or not members.enabled:
            return not _poly(qk)
        if qk is None or qk.t <= 0:
            return False
        # держатели и порог — те же, под которые правило просит многочлен (`lead_moves.poly_sync`)
        xs = sorted((RESERVE_X, *(parse_node(n)[1] + GATEWAY_X0 for n in members.gateways)))
        return (qk.m_gen == self._keys.info().m and qk.t == members.t(side)
                and sorted(h.x for h in qk.holders) == xs)

    def core(self, cur: sqlite3.Cursor) -> Core:
        view = self._engine.view
        d = self._engine.row(KEY, cur=cur).data
        assert isinstance(d, LeadData)
        out, back, inn = view(OutView, cur=cur), view(BackView, cur=cur), view(InView, cur=cur)
        ses, jrn = view(SessionView, cur=cur), view(JrnView, cur=cur)
        side = self.side(cur)
        paired = side is not None
        members: Members | None = None
        big: tuple[int, ...] = ()
        names: tuple[tuple[int, str], ...] = ()
        if side is not None:
            members, big, names = self._members(side, d)
        timing = self.timing()
        qk = self._qkeys()
        confirmed = qk is not None and qk.t > 0 and bool(qk.holders) and all(h.ok for h in qk.holders)
        form = d.active if d.active is not None else d.mine
        counted = Members(form) if form is not None else None
        keys_ok = counted is None or not counted.gateways or d.keys_ok or confirmed
        off = off_reasons(counted, acked=d.active is not None, timing=timing.fault(),
                          overlaps=tuple(self._overlaps()) if paired else (), big_slots=big, keys_ok=keys_ok,
                          line_differs=bool(ses.line_peer))
        q2 = out.state in GONE and back.state not in RELAY_BACK
        busy = (out.state not in ("home", "away") or back.state != "idle" or inn.state not in ("idle", "serving"))
        return Core(d=d, paired=paired, side=side, members=members, off=off, timing=timing, q2=q2,
                    leader=paired and not q2, out=out, busy=busy, jrn=jrn, ses=ses, keys_confirmed=confirmed, qk=qk,
                    gw_names=names)

    def facts(self, cur: sqlite3.Cursor) -> LeadFacts:
        c = self.core(cur)
        return LeadFacts(
            paired=c.paired, side=c.side, members=c.members, acked=c.d.active is not None, off=c.off,
            timing=c.timing, leader=c.leader, q2=c.q2, out=c.out.state, busy=c.busy,
            fleet=bool(self._updates.running()), jrn=c.jrn, guest=False, waiting=False, hook_foreign=False,
            tail_moved=False, peer_st=c.ses.peer_st, peer_alive=bool(self._session.alive()),
            peer_idle=_peer_idle(c.d, c.ses), code_box=self._keys.code_box() is not None,
            keys_confirmed=c.keys_confirmed, qkeys_fit=self._fit(c.side, c.members, c.qk),
            me=self._name() or (c.side or ""), peer=self._store.peer_name() if c.paired else "",
            gw_names=c.gw_names)


__all__ = ["Core", "Reader", "own_timing", "side_of"]
