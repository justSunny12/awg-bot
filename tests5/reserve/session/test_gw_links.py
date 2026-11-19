"""Живость своих шлюзов к зоне второго сервера (такт `tick:gw_links` внутри `reserve.liveness`, раз в минуту): шлюз
своей линии дольше `GW_DOWN_S` не видит зону (снимок: `rsv.seen = down` или `absent` при живом канале) —
`evt_reservePair_gateway_link_down` по шлюзу; снова видит — `..._up`; все не видят — `..._gateways_all_down` один раз,
снова видит хоть один — отметка снимается молча. Такт идёт при любом состоянии сессии канала пары."""
from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest

from awgbot.agent.reserve.session.model import GW_DOWN_S
from awgbot.agent.slots.model import Slot
from awgbot.agent.wire.gwchan.snapshot import RsvSnap, Snapshot

from ._make import PEER, Rig

TICK = 60


def _slot(n: int, *, usable: bool = True) -> Slot:
    return Slot(id=n, device=n, name=f"gw-{n}", label="", link=f"awgl{n}", preferred=n == 1, lan_mode=False,  # type: ignore[arg-type]
                lan_subnets=[], replacing=False, usable=usable, created_at="2026-11-01T00:00:00+00:00")


def _snap(seen: str, since: str) -> Snapshot:
    blank = {f.name: None for f in dataclasses.fields(Snapshot)}
    rsv = RsvSnap(seen=seen, since=since, gen=0, open=False, state="", primary="")   # type: ignore[arg-type]
    return Snapshot(**{**blank, "rsv": rsv})


class Gws:
    """Свои шлюзы стенда: слот → (видит ли зону, с какого момента не видит), живы ли каналы."""

    def __init__(self, rig: Rig, slots: list[Slot]) -> None:
        self.rig = rig
        self.seen: dict[int, tuple[str, str]] = {}
        self.alive: dict[int, bool] = {}
        rig.set(rig.slots, "list", slots)
        rig.slots.reset("snapshot").answer_with("snapshot", self._snapshot)
        rig.slots.reset("channel_alive").answer_with("channel_alive", lambda slot: self.alive.get(int(slot), False))

    def _snapshot(self, slot: int) -> Snapshot | None:
        got = self.seen.get(int(slot))
        return None if got is None else _snap(*got)

    def lost(self, slot: int, minutes: float, seen: str = "down") -> None:
        at = self.rig.clock.now() - timedelta(minutes=minutes)
        self.seen[slot] = (seen, self.rig.clock.clock.moment(at))

    def sees(self, slot: int) -> None:
        self.seen[slot] = ("ok", "")


def _of(rig: Rig, kind: str) -> list:
    return rig.events.of(f"evt_reservePair_{kind}")


def _minute(rig: Rig) -> None:
    rig.live_tick(TICK, grow=True)


def test_a_gateway_off_the_zone_longer_than_the_term_is_told_once_and_its_return_once(inviter):
    """Цена ошибки: администратор не знает, что шлюз не видит второй сервер (кворум без его голоса), — или узнаёт
    каждую минуту."""
    gws = Gws(inviter, [_slot(1), _slot(2)])
    gws.sees(1)
    gws.lost(2, GW_DOWN_S / 60 + 1)
    _minute(inviter)
    _minute(inviter)
    down = _of(inviter, "gateway_link_down")
    assert len(down) == 1, f"«шлюз не видит» сказано {len(down)} раз"
    assert down[0].fields["gateway"]["id"] == 2 and down[0].fields["peer"] == PEER and down[0].fields["since"]
    assert _of(inviter, "gateways_all_down") == []
    gws.sees(2)
    _minute(inviter)
    _minute(inviter)
    up = _of(inviter, "gateway_link_up")
    assert len(up) == 1 and up[0].fields["gateway"]["id"] == 2


def test_a_short_loss_is_not_told(inviter):
    """Цена ошибки: перезагрузка шлюза (минута без зоны) даёт администратору «шлюз не видит второй сервер»."""
    gws = Gws(inviter, [_slot(1)])
    gws.lost(1, GW_DOWN_S / 60 - 3)
    _minute(inviter)
    assert _of(inviter, "gateway_link_down") == []


def test_all_gateways_off_the_zone_say_one_extra_line_and_one_coming_back_drops_it_quietly(inviter):
    """Цена ошибки: «ни один шлюз не видит второй сервер» (кворум невозможен) не сказано или сказано на каждом такте;
    либо «все снова видят» шумит отдельным уведомлением."""
    gws = Gws(inviter, [_slot(1), _slot(2), _slot(5, usable=False)])
    gws.lost(1, GW_DOWN_S / 60 + 5)
    gws.lost(2, GW_DOWN_S / 60 + 2)
    _minute(inviter)
    _minute(inviter)
    assert len(_of(inviter, "gateway_link_down")) == 2
    alls = _of(inviter, "gateways_all_down")
    assert len(alls) == 1 and alls[0].fields["peer"] == PEER and alls[0].fields["since"]
    gws.sees(1)
    _minute(inviter)
    assert len(_of(inviter, "gateway_link_up")) == 1
    assert len(_of(inviter, "gateways_all_down")) == 1, "отметка «все не видят» не снята молча"
    gws.lost(1, GW_DOWN_S / 60 + 1)
    _minute(inviter)
    assert len(_of(inviter, "gateways_all_down")) == 2, "после снятия отметки «все не видят» не сказано заново"


@pytest.mark.parametrize("alive, told", [(True, 1), (False, 0)])
def test_absent_counts_only_for_a_gateway_on_its_channel(inviter, alive, told):
    """Цена ошибки: шлюз без канала (снимок устарел) объявлен не видящим зону; либо шлюз на связи, у которого раздела
    резерва нет вовсе, считается видящим."""
    gws = Gws(inviter, [_slot(1)])
    gws.lost(1, GW_DOWN_S / 60 + 1, seen="absent")
    gws.alive[1] = alive
    _minute(inviter)
    assert len(_of(inviter, "gateway_link_down")) == told


def test_the_gateway_tick_runs_with_the_pair_session_open(inviter):
    """Цена ошибки: пока сессия канала пары открыта, шлюз, потерявший зону второго сервера, молчит — а именно его
    голоса не хватит кворуму, когда второй сервер пропадёт."""
    inviter.run()
    inviter.open()
    assert inviter.view().up is True
    gws = Gws(inviter, [_slot(1)])
    gws.lost(1, GW_DOWN_S / 60 + 1)
    _minute(inviter)
    _minute(inviter)
    assert len(_of(inviter, "gateway_link_down")) == 1
    assert len(_of(inviter, "gateways_all_down")) == 1


def test_without_a_pair_there_is_no_gateway_tick(inviter):
    """Цена ошибки: сервер без пары говорит «шлюз не видит второй сервер»."""
    gws = Gws(inviter, [_slot(1)])
    gws.lost(1, GW_DOWN_S / 60 + 1)
    inviter.unpaired()
    _minute(inviter)
    assert _of(inviter, "gateway_link_down") == []
