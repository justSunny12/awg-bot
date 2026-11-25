"""guest_facts.py — снимок фактов автомата `quorum_lead` у гостевого экземпляра (`lead_table.LeadReader`).

Гость — лидер линии основы у второго сервера. Состав и цифры приходят словом хозяина и живут в памяти процесса
(`GuestSet`): в строке автомата состава нет, после перезапуска гость ждёт состав заново. Машине лидера действующий
состав отдаётся подменой `LeadData.active` в снимке; `Core.paired` здесь значит «состав есть» — по нему сверка решает,
нужна ли машина. У фактов переходов `paired` ложно: правила сервера о паре гостю закрыты.

Кворум линии, выключенный словом хозяина, — непустое `off` снимка: по нему сверка снимает машину лидера, а правило
снятия ограждения срабатывает.

Пары, сессии, переездов и ключей у гостя нет: эти части снимка — постоянные. Журнал — проекцией `JrnView`, «адрес
приёма не здесь» и «хвост из открытия не перенесён» — проекцией `GuestInView`.
"""
from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass, replace
from typing import Final

from awgbot.agent.quorum.model import Members, Off, Timing
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.views import GuestInView, JrnView, OutView, SessionView
from awgbot.agent.reserve.quorum.lead_facts import Core
from awgbot.agent.reserve.quorum.lead_needs import ServerName
from awgbot.agent.reserve.quorum.lead_table import KEY
from awgbot.agent.reserve.quorum.model import LeadData, LeadFacts
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, Side, other_side

HOME: Final = OutView(state="home", step="", episode="", epoch=0, since=None, due=None, kind=None, why=None,
                      tg_checked=False)
NO_SESSION: Final = SessionView(up=False, since=None, down_since=None, peer_st=None, peer_st_at=None,
                                peer_version="", line_peer="")
GENERATION: Final = 1                    # поколения слово хозяина не несёт; машины его не сверяют
# Причины выключения хозяин не называет. Коду нужно одно — не быть из «ненадолго у меня» (`lead_fence.BRIEF_OFF`:
# `keys`, `not_acked`): такой код правило снятия ограждения удержало бы. Наружу код не идёт — `st_part().why` пусто.
LINE_OFF: Final[tuple[Off, ...]] = (Off("no_gateways"),)


@dataclass(frozen=True)
class GuestSet:
    """Состав от хозяина: линия основы, её узлы, цифры лидера (порт ответчика — `timing.port`); `active` — кворум
    линии включён (слово хозяина)."""
    l: Side
    members: tuple[Node, ...]
    timing: Timing
    active: bool = True


class GuestReader:
    def __init__(self, engine: Engine, *, name: ServerName | None = None,
                 peer_name: ServerName | None = None) -> None:
        self._engine: Final = engine
        self._name: Final = name
        self._peer_name: Final = peer_name
        self._lock: Final = threading.Lock()     # только память состава: под ним нет ни базы, ни движка
        self._got: GuestSet | None = None

    # ── память состава ───────────────────────────────────────────────────────
    def put(self, got: GuestSet | None) -> None:
        with self._lock:
            self._got = got

    def got(self) -> GuestSet | None:
        with self._lock:
            return self._got

    # ── снимки ───────────────────────────────────────────────────────────────
    def core(self, cur: sqlite3.Cursor | None = None) -> Core:
        d = self._engine.row(KEY, cur=cur).data
        assert isinstance(d, LeadData)
        jrn = self._engine.view(JrnView, cur=cur)
        got = self.got()
        if got is None:
            return Core(d=d, paired=False, side=None, members=None, off=(), timing=Timing(), q2=False, leader=True,
                        out=HOME, busy=False, jrn=jrn, ses=NO_SESSION, keys_confirmed=False, qk=None)
        form = MembersForm(got.l, GENERATION, got.members)
        return Core(d=replace(d, mine=None, active=form), paired=True, side=got.l, members=Members(form),
                    off=() if got.active else LINE_OFF, timing=got.timing, q2=False, leader=True, out=HOME,
                    busy=False, jrn=jrn, ses=NO_SESSION, keys_confirmed=False, qk=None)

    def facts(self, cur: sqlite3.Cursor | None = None) -> LeadFacts:
        return self.facts_of(self.core(cur), cur)

    def facts_of(self, c: Core, cur: sqlite3.Cursor | None = None) -> LeadFacts:
        """Факты из готового снимка: строка и журнал второй раз не читаются — между чтениями журнал мог смениться,
        и суждение шло бы по смеси двух моментов."""
        g = self._engine.view(GuestInView, cur=cur)
        side = c.side
        return LeadFacts(
            paired=False, side=side, members=c.members, acked=side is not None, off=c.off, timing=c.timing,
            leader=True, q2=False, out="home", busy=False, fleet=False, jrn=c.jrn, guest=True,
            waiting=side is None, hook_foreign=g.hook_foreign, tail_moved=not g.open_tail, peer_st=None,
            peer_alive=False, peer_idle=False, code_box=False, keys_confirmed=False, qkeys_fit=True,
            me=_named(self._name, side or ""),
            peer=_named(self._peer_name, other_side(side) if side is not None else ""))


def _named(port: ServerName | None, letter: str) -> str:
    """Имя полям событий: по шву; шва нет, он молчит или отказал — буква линии (снимок перехода из-за имени не
    падает)."""
    if port is None:
        return letter
    try:
        said = port()
    except Exception:                            # noqa: BLE001 — имя не стоит перехода
        return letter
    return str(said) if said else letter


__all__ = ["GENERATION", "GuestReader", "GuestSet", "HOME", "LINE_OFF", "NO_SESSION"]
