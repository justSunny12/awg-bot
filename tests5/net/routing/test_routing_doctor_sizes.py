"""Диагностика берёт размеры наборов у `route.sizes`, имена — у `route.state`; такт живости и сверка состава
размеров не читают (это чтение элементов наборов — только по случаю).

Цена ошибки: размеры, читаемые тактом, — элементы всех наборов назначений каждые полминуты; диагностика,
которая берёт размеры не того набора, — «пусто» у набора, в котором адреса есть.
"""
from __future__ import annotations

from awgbot.agent.routing.model import BASE_SET

from .test_routing_doctor import _ready, _run


def test_the_doctor_takes_sizes_of_the_learned_sets_from_sizes(make):
    w = _ready(make)
    w.route.dst.add("vpn_u7")
    w.route.dst_count["vpn_u7"] = 3
    got = _run(w)
    assert got["set"] == ("ok", None, {"count": 3}, {"set": "vpn_u7"})
    calls = [a for op, a in w.route.journal if op == "route.sizes"]
    assert calls == [{"names": (BASE_SET, "vpn_u7")}], calls


def test_liveness_and_the_sync_never_read_sizes(make):
    w = _ready(make)
    for _ in range(3):
        w.tick("routing.liveness")
        w.clock.shift(seconds=31)
    w.tick("routing.sync")
    assert w.route.ops("route.sizes") == []
    assert w.route.ops("route.state"), "такты не читали строение — проверка ничего не доказывает"


def test_a_refused_sizes_read_is_unknown_and_stops(make):
    w = _ready(make)
    w.route.refuse("route.sizes", "unavailable", "connect")
    got = _run(w)
    assert got["set"] == ("unknown", "core", {}, {"op": "route.sizes", "code": "unavailable"})
    assert "acct" not in got
