"""Подготовка второго интерфейса и включение переезда: интерфейс — строкой `peers`, состав замораживается, двойники
рождаются, коды передачи и резолвер идут за ними; повтор не задваивает.

Цена ошибки: после подготовки служба ждёт перезапуска, хотя он не нужен; модуль пишет настройки второго интерфейса
мимо `peers`, и после перезапуска их два; повторное включение рождает второго двойника тому же устройству — человеку
два конфига; ссылка передачи устройства, выданная до переезда, ведёт на старую запись и после финала не открывается;
двойники рождаются с мёртвым DNS; переезд затевается, пока пользователи у второго сервера или идёт ход резерва;
второе нажатие «включить» посреди первого рождает двойников дважды.
"""
from __future__ import annotations

import pytest

from awgbot.agent.migration.model import Held
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import MAIN, NEXT


def _admin(w, fn, *args):
    with w.admin_as():
        return fn(*args)


# ── подготовка ───────────────────────────────────────────────────────────────

def test_prepare_defines_the_window_interface_through_peers_and_needs_no_restart(w):
    got = _admin(w, w.migration.prepare, None, "")
    calls = w.peers.api.calls_of("iface_define")
    assert len(calls) == 1 and calls[0]["iface"] != MAIN and calls[0]["port"] is None
    assert calls[0]["subnet_prefix"] and calls[0]["subnet_prefix"] != "192.0.2", \
        "второй интерфейс получил подсеть основного"
    assert got.interface == calls[0]["iface"]
    st = w.migration.state()
    assert (st.stage, st.interface, st.restart) == ("prepared", got.interface, "")
    assert "unit.restart" not in w.host.ops(), "после подготовки служба перезапущена"
    assert w.layers["migration"].conf.puts == [], "модуль записал настройки второго интерфейса"


def test_prepare_passes_the_named_port_and_subnet(w):
    _admin(w, w.migration.prepare, 51999, "203.0.113")
    call = w.peers.api.calls_of("iface_define")[0]
    assert (call["port"], call["subnet_prefix"]) == (51999, "203.0.113")


@pytest.mark.parametrize("prefix", ["192.0.2", "999.1.1", "10.8", "a.b.c"])
def test_a_subnet_of_the_main_interface_or_not_by_form_is_refused(w, prefix):
    e = refused(_admin, w, w.migration.prepare, None, prefix)
    assert (e.name, e.data["why"]) == ("failed", "subnet")
    assert w.peers.api.calls_of("iface_define") == []


def test_a_refused_interface_is_script_with_the_executor_outcome(w):
    w.peers.api.reset("iface_define").refuse("iface_define", "failed",
                                             {"why": "script", "end": "refused", "ran_why": "exit", "detail": "DUMMY"})
    e = refused(_admin, w, w.migration.prepare, None, "")
    assert (e.name, e.data["why"]) == ("failed", "script")
    assert (e.data["end"], e.data["ran_why"], e.data["detail"]) == ("refused", "exit", "DUMMY"), \
        "исход исполнителя потерян или затёр код отказа"
    assert w.migration.state().stage == "off"


def test_a_host_refusal_of_the_interface_is_script_with_the_refusal_fields(w):
    from awgbot.agent.kernel.host import HostRefusal, HostRefused
    err = HostRefused(HostRefusal(op="iface.define", code="failed", why="exit", detail="DUMMY"))
    w.peers.api.reset("iface_define").raises("iface_define", err)
    e = refused(_admin, w, w.migration.prepare, None, "")
    assert (e.data["why"], e.data["op"], e.data["code"], e.data["cause"]) == ("script", "iface.define", "failed",
                                                                              "exit")


def test_a_second_prepare_is_blocked_by_the_prepared_window(w):
    w.prepared()
    e = refused(_admin, w, w.migration.prepare, None, "")
    assert (e.data["why"], e.data["blocked"]) == ("blocked", "prepared")
    assert len(w.peers.api.calls_of("iface_define")) == 1


# ── включение ────────────────────────────────────────────────────────────────

def test_start_without_the_window_is_not_prepared(w):
    w.dev(w.user(700))
    e = refused(_admin, w, w.migration.start)
    assert (e.name, e.data["why"]) == ("failed", "not_prepared")
    assert len(w.devices.all()) == 1, "двойник родился без второго интерфейса"


def test_start_freezes_the_composition_and_gives_each_device_a_twin(w):
    a, b = w.user(700, "Ann"), w.user(701, "Bob")
    d1, d2, d3 = w.dev(a, "Phone"), w.dev(a, "Laptop"), w.dev(b, "Phone")
    w.prepared()
    preview = w.migration.start_preview()
    assert (preview.profiles, preview.devices, preview.create) == (2, 3, 3)
    got = _admin(w, w.migration.start)
    assert (got.started, got.born, got.already, got.devices, got.profiles, got.failed) == (True, 3, 0, 3, 2, [])
    for d in (d1, d2, d3):
        twin = w.twin(d)
        assert twin is not None and w.devices.get(twin).iface == NEXT, f"устройству {d} двойник не родился"
    st = w.migration.state()
    assert st.stage == "running" and st.blocked == "running"
    p = w.migration.progress()
    assert (p.devices_done, p.devices_total, p.profiles_done, p.profiles_total, p.complete) == (0, 3, 0, 2, False)


def test_the_window_resolver_is_up_before_the_twins(w):
    d = w.dev(w.user(700))
    seen: list[int] = []
    w.resolver.reset("moving_start").answer_with("moving_start", lambda iface: (seen.append(len(w.devices.all())),
                                                                                 "198.51.100.1")[1])
    w.started()
    assert seen == [1], "двойники родились раньше резолвера окна"
    assert w.resolver.calls_of("moving_start")[0]["iface"] == w.migration.state().interface
    assert w.twin(d) is not None


def test_a_dead_resolver_stops_the_start_before_any_twin(w):
    w.dev(w.user(700))
    w.prepared()
    w.resolver.reset("moving_start").refuse("moving_start", "failed", {"why": "dns"})
    e = refused(_admin, w, w.migration.start)
    assert e.data["why"] == "resolver"
    assert len(w.devices.all()) == 1, "двойник родился с мёртвым DNS"
    assert w.migration.state().stage != "running"


def test_a_handover_code_follows_the_device_to_its_twin(w):
    p = w.user(700)
    d = w.dev(p)
    with w.as_(700):
        w.devices.handover(d)
    w.started()
    twin = w.twin(d)
    assert w.identity.code_live("holder", twin), "ссылка передачи осталась у старой записи"
    assert not w.identity.code_live("holder", d)


def test_a_second_start_creates_the_missing_and_doubles_nothing(w):
    p = w.user(700)
    d1, d2 = w.dev(p, "Phone"), w.dev(p, "Laptop")
    w.prepared()
    err = w.wires.refuse("put")                         # первый пир окна не встал, следующие встают
    w.wires.port.reset("put").raises("put", err).answer_with("put", w.wires._put)
    first = _admin(w, w.migration.start)
    assert (first.born, len(first.failed)) == (1, 1)
    again = _admin(w, w.migration.start)
    assert (again.born, again.already, again.failed) == (1, 1, []), "повтор не досоздал недостающего"
    third = _admin(w, w.migration.start)
    assert (third.born, third.already) == (0, 2)
    assert all(len(w.devices.pair(d)) == 2 for d in (d1, d2)) and len(w.devices.all()) == 4, \
        "повтор включения родил второго двойника"


def test_a_twin_that_is_not_born_is_named(w):
    a = w.user(700, "Ann")
    w.dev(a, "Phone")
    w.prepared()
    w.wires.refuse("put")
    got = _admin(w, w.migration.start)
    assert [(n.profile, n.device) for n in got.failed] == [("Ann", "Phone")], "кому двойник не родился — не назван"
    assert got.born == 0


def test_an_empty_composition_is_complete(w):
    w.started()
    assert w.migration.progress().complete is True, "пустой состав — не завершённость"


@pytest.mark.parametrize("op", ["prepare", "start", "cancel", "finish"])
@pytest.mark.parametrize("held", [Held(why="away", peer="Beta"), Held(why="reserve_hosting", peer="Beta"),
                                  Held(why="reserve_busy", peer="Beta", busy="returning")])
def test_the_pair_holds_the_lever(w, op, held):
    w.hold.reset("held").answer("held", held)
    args = (None, "") if op == "prepare" else ()
    e = refused(_admin, w, getattr(w.migration, op), *args)
    assert (e.name, e.data["why"], e.data["peer"]) == ("failed", held.why, "Beta")
    if held.busy:
        assert e.data["busy"] == held.busy
    assert w.peers.api.calls_of("iface_define") == [] and len(w.devices.all()) == 0


def test_a_second_start_during_the_first_is_busy(w):
    """Второе нажатие посреди включения: рычаг занят, второго рождения нет."""
    w.dev(w.user(700))
    w.prepared()
    inner: list[object] = []

    def during(iface: str) -> str:
        try:
            with w.admin_as():
                w.migration.start()
            inner.append("passed")
        except ApiError as e:
            inner.append((e.name, e.data.get("why")))
        return "198.51.100.1"
    w.resolver.reset("moving_start").answer_with("moving_start", during)
    _admin(w, w.migration.start)
    assert inner == [("failed", "busy")], "второе включение посреди первого прошло"
    assert len(w.devices.all()) == 2


# ── поколение ────────────────────────────────────────────────────────────────

def test_a_migration_started_by_a_kernel_change_cannot_be_started_by_hand_or_cancelled(make):
    from ._make import host_fake
    w = make(host=host_fake(applied=1, target=2))
    st = w.migration.state()
    assert (st.generation, st.blocked) == (None, None), "цель поколения без идущего переезда — не переезд сменой ядра"
    w.started()
    st = w.migration.state()
    assert (st.generation, st.blocked) == (2, "generation")
    e = refused(_admin, w, w.migration.prepare, None, "")
    assert (e.data["why"], e.data["blocked"]) == ("blocked", "generation")
    e = refused(_admin, w, w.migration.cancel)
    assert (e.data["why"], e.data["generation"]) == ("blocked", 2), "переезд, затеянный сменой ядра, отменён"


def test_the_generation_reads_the_host_file_and_refuses_when_unknown(w):
    g = w.migration.generation()
    assert g.applied == 1 and g.pending is False
    w.host.reset("host.awg_gen").refuse("host.awg_gen", "failed", why="read")
    e = refused(w.migration.generation)
    assert (e.name, e.data["via"], e.data["op"]) == ("unavailable", "core", "host.awg_gen"), \
        "не прочитано поколение — прочитано как первое"
