"""cand_card.py — карточка «голоса о боте второй стороны»: чтение `Quorum.peer` глазами кандидата её линии.

Включён ли её кворум и сколько у неё голосующих — по её слову и её действующему составу (снимок `CandReader.core`,
без соседей-служб); свой взгляд — как его отдаёт свой голосующий, сырой: слепота показывается отдельным полем, а не
подменой взгляда. Шлюзы её основы — по её действующему составу в его порядке: взгляд шлюза — его последнее слово по
гостевому каналу, пока канал жив; слова нет либо канал не жив — шлюз «молчит». Счёт машины кандидата — пока машина
есть.

Слепота своего зонда — по секундам подряд, которые пробы не уходят из сокета, и тому же пределу, что у суждения для
машины (`cand_blind.OwnEye`); само суждение чтение не зовёт: у него память эпизодов и строки журнала, а экран их
трогать не должен. Голосующего нет вовсе — слепоты карточка не показывает: срок «голосующего нет» ведёт только то
суждение.

Ничего не пишет, своей памяти и замка нет. Снимок читается своей читающей транзакцией; живость гостевых каналов
спрашивается вне замка держателя машины.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Callable, Final

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.views import CandView
from awgbot.agent.reserve.quorum.cand_facts import CandCore, CandReader, voters_of
from awgbot.agent.reserve.quorum.cand_hold import CandHold, HoldSnap
from awgbot.agent.reserve.quorum.cand_needs import OwnSeenRead
from awgbot.agent.reserve.quorum.cand_take import slot_of
from awgbot.agent.reserve.quorum.card import moment_of
from awgbot.agent.reserve.quorum.lead_moves import blind_limit
from awgbot.agent.reserve.quorum.probe_model import probe_iface
from awgbot.agent.reserve.res.model import CandidateCount, GatewayVoice, QuorumPeer
from awgbot.agent.reserve.session.api import GuestLink
from awgbot.proto.types import Moment


class PeerCard:
    def __init__(self, kernel: Kernel, reader: CandReader, hold: CandHold, own: OwnSeenRead, guest: GuestLink,
                 clock: Clock, mono: Callable[[], float], *, view: Callable[[], CandView]) -> None:
        self._kernel: Final = kernel
        self._reader: Final = reader
        self._hold: Final = hold
        self._own: Final = own
        self._guest: Final = guest
        self._clock: Final = clock
        self._mono: Final = mono
        self._view: Final = view

    def peer(self) -> QuorumPeer | None:
        """Голоса о боте второй стороны; пары нет — `None`."""
        with self._kernel.tx() as cur:
            c = self._reader.core(cur)
        side = c.side
        if not c.paired or side is None:
            return None
        active = c.quo is not None and bool(c.quo.active)
        seen = self._own(probe_iface(side, "h"))
        last = seen.last if seen is not None else None
        blind: Moment | None = None
        if active and seen is not None and seen.blind_s >= blind_limit(c.own.up_s):
            blind = self._clock.moment(self._clock.now() - timedelta(seconds=float(seen.blind_s)))
        now = self._mono()
        tie_since = self._view().tie_since
        return QuorumPeer(
            active=active, voters=voters_of(c.members, side),
            my_view=seen.view if seen is not None else "new", my_since=seen.since if seen is not None else None,
            yes=int(last.y) if last is not None else 0, yes_of=int(last.v) if last is not None else 0,
            gateways=self._gateways(c), blind_since=blind,
            candidate=self._count(self._hold.snap(now), now, tie_since is not None), tie_since=tie_since)

    def _gateways(self, c: CandCore) -> tuple[GatewayVoice, ...]:
        if c.members is None:
            return ()
        said = self._hold.views()
        out: list[GatewayVoice] = []
        for node in c.members.form.members:
            slot = slot_of(node)
            if not slot:
                continue                                 # серверы — не шлюзы: свой взгляд показан отдельно
            word = said.get(slot)
            # слово без живого канала о нынешнем взгляде шлюза ничего не говорит — то же правило, что в счёте машины
            if word is not None and self._guest.alive(slot):
                out.append(GatewayVoice(node=node, slot=slot, view=word.w, since=moment_of(self._clock, word.since),
                                        silent=False))
            else:
                out.append(GatewayVoice(node=node, slot=slot, view="new", since=None, silent=True))
        return tuple(out)

    def _count(self, snap: HoldSnap | None, now: float, tie_told: bool) -> CandidateCount | None:
        if snap is None:
            return None
        deadline: Moment | None = None
        if snap.ripe is not None:
            # срок — впереди: «сейчас» плюс остаток; уже пришедший — «сейчас» (машина решит ближайшим шагом)
            deadline = self._clock.moment(self._clock.now() + timedelta(seconds=max(0.0, snap.ripe - now)))
        return CandidateCount(tie=tie_told, see=len(snap.tally.yes), no=len(snap.tally.no), deadline=deadline,
                              own=snap.own or "new")


__all__ = ["PeerCard"]
