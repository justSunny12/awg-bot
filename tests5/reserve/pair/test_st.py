"""Слово `st` второй стороны автомату `pair`: строка пары (имя, адрес, бот), направления переезда по смене —
по разу на расхождение; строки `pair.T31`, `T33`."""
from __future__ import annotations

from awgbot.agent.reserve.res.model import Direction

from ._make import SID, Rig, link_inviter, peer_st


def _dir_events(rig: Rig, kind: str) -> list:
    return rig.events.of(kind)


def test_st_updates_the_pair_row_by_what_the_other_side_says(inviter: Rig):
    """Цена ошибки: второй сервер сменил имя или собственный адрес, а пара держит прежние — переезд ведёт
    пользователей на старый адрес."""
    link_inviter(inviter)
    inviter.pairing.word_in(peer_st(name="Gamma", host="gamma.example.org"), sid=SID)
    peer = inviter.store.peer()
    assert (peer.name, peer.host) == ("Gamma", "gamma.example.org")
    assert inviter.fired("T31"), f"не по строке T31: {inviter.rules()}"


def test_a_direction_off_is_told_once_per_direction_and_on_again_once(inviter: Rig):
    """Цена ошибки: «направление выключено» приходит на каждое `st` (раз в такт), не приходит вовсе, либо «снова
    готово» не снимает его."""
    link_inviter(inviter)
    inviter.direction = lambda src, dst: Direction(ok=False, why="release", side="me", need="5.1.0")
    inviter.st_in(peer_st())
    inviter.st_in(peer_st())
    off = _dir_events(inviter, "evt_reservePair_direction_off")
    assert sorted(e.fields.get("direction") for e in off) == ["in", "out"], f"выключено не по разу: {off}"
    assert all(e.fields.get("reason") == "release" and e.fields.get("need") == "5.1.0" for e in off)
    inviter.direction = lambda src, dst: Direction(ok=True)
    inviter.st_in(peer_st())
    inviter.st_in(peer_st())
    on = _dir_events(inviter, "evt_reservePair_direction_on")
    assert sorted(e.fields.get("direction") for e in on) == ["in", "out"], f"«снова готово» не по разу: {on}"
    assert len(_dir_events(inviter, "evt_reservePair_direction_off")) == 2
    assert inviter.fired("T33"), f"не по строке T33: {inviter.rules()}"


def test_ready_directions_from_the_start_say_nothing(inviter: Rig):
    """Цена ошибки: «снова готово» без предшествующего «выключено» — шум на каждой новой паре."""
    link_inviter(inviter)
    inviter.st_in(peer_st())
    assert _dir_events(inviter, "evt_reservePair_direction_on") == []
    assert _dir_events(inviter, "evt_reservePair_direction_off") == []
