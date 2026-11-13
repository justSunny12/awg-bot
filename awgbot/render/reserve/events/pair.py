"""pair.py — шаблоны событий связи пары серверов (`reservePair`): связь с
резервом, сопряжение и его снятие, совместимость направлений, администратор
второго сервера, шлюзы и резерв, пакеты гостевой зоны, адреса сторон пары."""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.reserve import gw, pair

from . import words
from .fields import ref_name, text


@template(ev.evt_reservePair_admin_changed)
def _admin_changed(s: Shown) -> str:
    return pair.peer_admin_changed(text(s, "peer"))


@template(ev.evt_reservePair_admin_clash)
def _admin_clash(s: Shown) -> str:
    return pair.peer_admin_clash(text(s, "peer"))


@template(ev.evt_reservePair_direction_off)
def _direction_off(s: Shown) -> str:
    return pair.direction_off(text(s, "peer"), text(s, "reason"))


@template(ev.evt_reservePair_direction_on)
def _direction_on(s: Shown) -> str:
    return pair.direction_on(text(s, "peer"))


@template(ev.evt_reservePair_gateway_link_down)
def _gateway_link_down(s: Shown) -> str:
    return gw.gateway_reserve_down(ref_name(s, "gateway"), text(s, "peer"), text(s, "since"), tz=s.tz)


@template(ev.evt_reservePair_gateway_link_up)
def _gateway_link_up(s: Shown) -> str:
    return gw.gateway_reserve_up(ref_name(s, "gateway"), text(s, "peer"))


@template(ev.evt_reservePair_gateways_all_down)
def _gateways_all_down(s: Shown) -> str:
    return gw.gateways_reserve_all_down(text(s, "peer"), text(s, "since"), tz=s.tz)


@template(ev.evt_reservePair_own_address_differs, variants=("pair",))
def _own_address_differs(s: Shown) -> str:
    return pair.own_address_differs(text(s, "peer"), text(s, "seen"), text(s, "own"))


@template(ev.evt_reservePair_own_address_differs, variants=("gateway",))
def _own_address_differs_gateway(s: Shown) -> str:
    return pair.own_address_differs_gateway(ref_name(s, "gateway"), text(s, "seen"), text(s, "own"))


@template(ev.evt_reservePair_paired)
def _paired(s: Shown) -> str:
    return words.linked(text(s, "peer"), text(s, "bot"))


@template(ev.evt_reservePair_peer_address_changed)
def _peer_address_changed(s: Shown) -> str:
    return pair.peer_address_changed(text(s, "peer"), text(s, "addr"))


@template(ev.evt_reservePair_peer_down)
def _peer_down(s: Shown) -> str:
    return pair.peer_down(text(s, "peer"), text(s, "since"), tz=s.tz)


@template(ev.evt_reservePair_peer_up)
def _peer_up(s: Shown) -> str:
    return pair.peer_up(text(s, "peer"))


@template(ev.evt_reservePair_same_base)
def _same_base(s: Shown) -> str:
    return pair.pair_same_base(text(s, "peer"))


@template(ev.evt_reservePair_unconfirmed)
def _unconfirmed(s: Shown) -> str:
    return pair.pair_unconfirmed(text(s, "peer"))


@template(ev.evt_reservePair_unpaired)
def _unpaired(s: Shown) -> str:
    return pair.peer_unpaired(text(s, "peer"))


@template(ev.evt_reservePair_zone_tools_failed)
def _zone_tools_failed(s: Shown) -> str:
    return pair.zone_tools_failed(text(s, "reason"))
