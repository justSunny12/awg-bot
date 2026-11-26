"""session.py — исполнитель `Session` и `GuestLink` одной сборки: части сеанса связаны здесь и только здесь.

`Session` — канал пары (`pairlink.Channel`), разбор входящих (`inbound.Inbound`), живость и такт (`liveness`), адрес
второй стороны (`endpoint.Endpoints`); `GuestLink` — гостевой канал (`guestlink.Guest`). Исполнители действий движка:
`PairSay` — `Inbound.execute` поверх отправки канала; `GwSay` — шлюзу основы гостевым каналом (`mine=False`), своему
шлюзу — каналом конфигурации слотов (`slots.say`; одно имя действия — один исполнитель у движка).
"""
from __future__ import annotations

import threading
from typing import cast

from awgbot.agent.reserve.acts.model import PeerAddr
from awgbot.agent.reserve.fsm.engine import Outcome
from awgbot.agent.reserve.fsm.table import Event, GwSay
from awgbot.agent.reserve.session._ctx import Ctx, log
from awgbot.agent.reserve.session.endpoint import Endpoints
from awgbot.agent.reserve.session.guestlink import Guest
from awgbot.agent.reserve.session.inbound import Inbound
from awgbot.agent.reserve.session.liveness import Live, Ticker, ping_word
from awgbot.agent.reserve.session.model import GwPeer
from awgbot.agent.reserve.session.pairlink import Channel
from awgbot.agent.wire.gwchan.kinds import Json, Kind
from awgbot.agent.wire.pair.guest import GwWord
from awgbot.agent.wire.pair.st import St
from awgbot.agent.wire.pair.words import Word
from awgbot.agent.wire.quorum import words as qw
from awgbot.proto.types import Addr4

EV_GW_SAID = "effect:gw_said"
EV_GW_LOST = "effect:gw_lost"


class PairSession:
    def __init__(self, c: Ctx, guest: Guest) -> None:
        self._c = c
        self._guest = guest
        self._live = Live(c.mono)
        self._ep = Endpoints(c)
        self._in = Inbound(c, word=self._live.word, pong=self._live.pong, st_seen=self._ep.st_seen)
        self._chan = Channel(c, self._in, self._ep.you)
        self._tick = Ticker(c, self._live, ping=lambda n: self._chan.say(ping_word(n)), drop=self._chan.drop,
                            wake=self._chan.wake, st_changed=self._chan.st_changed, st_tick=self._chan.st_tick,
                            guest_tick=guest.tick, unpaired=self._unpaired)

    # ── слова ────────────────────────────────────────────────────────────────
    def say(self, word: Word) -> bool:
        return self._chan.say(word)

    def alive(self) -> bool:
        return self._chan.open() and not self._live.down()

    def peer_st(self) -> St | None:
        return self._c.own_data().peer_st

    def st_changed(self) -> None:
        self._chan.st_changed()

    # ── адрес второй стороны ─────────────────────────────────────────────────
    def you(self) -> Addr4 | None:
        return self._ep.you()

    def gw_seen(self, slot: int, srv_ep: Addr4 | None) -> None:
        self._ep.gw_seen(slot, srv_ep)

    def endpoint(self) -> PeerAddr:
        return self._ep.read()

    def endpoint_put(self, endpoint: str) -> PeerAddr:
        return self._ep.put(endpoint)

    # ── такты и долгая задача ────────────────────────────────────────────────
    def run(self, stop: threading.Event) -> None:
        self._chan.run(stop)

    def liveness(self) -> None:
        self._tick.tick()

    def endpoint_tick(self) -> None:
        seen = self._ep.tick()
        if seen is None:
            self._guest.hints.reset()
            return
        self._guest.addr_tick(*seen)

    # ── исполнители действий ─────────────────────────────────────────────────
    def pair_say(self, effect: object, key: str) -> Outcome | None:
        return self._in.execute(effect, key, self._chan.send_any)

    def gw_say(self, effect: object, key: str) -> Outcome | None:
        assert isinstance(effect, GwSay)
        word = effect.word
        kind = str(getattr(word, "KIND"))
        if not effect.mine:
            sent = self._guest.say(effect.slot, word)
        elif isinstance(word, qw.QView | qw.QAsk | qw.QTake | qw.QRel | qw.QNeed | qw.QShare | qw.QPause | qw.QState):
            body = cast("dict[str, Json]", qw.encode(word))
            sent = self._c.slots.say(effect.slot, cast(Kind, kind), body)
        else:
            log.warning("канал пары: слово «%s» своему шлюзу %s — не слово кворума, не отправлено", kind, effect.slot)
            return None
        if sent:
            return Event(EV_GW_SAID, (int(effect.slot), kind))
        return Event(EV_GW_LOST, (int(effect.slot), kind)) if effect.once else None

    def _unpaired(self) -> None:
        self._in.forget()
        self._ep.forget()


class GuestLinkImpl:
    def __init__(self, guest: Guest) -> None:
        self._g = guest

    def say(self, slot: int, word: GwWord) -> bool:
        return self._g.say(slot, word)

    def alive(self, slot: int) -> bool:
        return self._g.alive(slot)

    def peers(self) -> tuple[GwPeer, ...]:
        return self._g.peers()

    def state_changed(self) -> None:
        self._g.state_changed()

    def run(self, stop: threading.Event) -> None:
        self._g.run(stop)


__all__ = ["EV_GW_LOST", "EV_GW_SAID", "GuestLinkImpl", "PairSession"]
