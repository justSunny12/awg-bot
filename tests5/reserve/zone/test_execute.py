"""Исполнитель действий автоматов над зоной (`Zone.execute`) и фоновая установка пакетов (`tools_install`).

Цена ошибки: действие, исполненное мимо подсетей из настроек, поднимает зону не там, где её ждёт таблица; отказ скрипта
или службы хоста без кода — автомат приёма не знает, повторять или срываться, и администратор видит «что-то пошло не
так»; предупреждение, ставшее отказом, срывает приём, который прошёл; повтор действия под тем же ключом после
перезапуска зовёт скрипт второй раз — второй подъём клона поверх живого гостя или повторное снятие зоны; гость,
стартующий без потолка памяти по своей базе, замирает на MemoryHigh; установка пакетов, держащая вызывающего до
20 минут, вешает включение «Готов быть резервом»; срыв установки, о котором не сказано, — сервер молча не готов.
"""
from __future__ import annotations

import json
import threading
from dataclasses import replace

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.zone.model import (EV_FAILED, EV_OK, ZoneDone, ZoneFailed, ZoneGuestPut, ZoneGuestStart,
                                             ZoneGuestStop, ZoneLinksDrop, ZoneRefused, ZoneRelay, ZoneRelayFlush,
                                             ZoneServe, ZoneShell, ZoneStore, ZoneTeardown, ZoneTools, ZoneWipe)
from awgbot.core.zone.model import GuestSizes, guest_memory_mb, store_mb
from tests5.reserve.zone import _make as M
from tests5.reserve.zone._make import CHANNEL_PORT, MIB, PLAN_OK, ask, refusal


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    return M.make(tmp_path)


def ok(op: str, warns: tuple[str, ...] = ()) -> Event:
    return Event(EV_OK, ZoneDone(op=op, warns=warns))           # type: ignore[arg-type]


# ── каждое действие: вызов стороны хоста и исход ─────────────────────────────
# (действие, операция стороны хоста, аргументы сверх nets, имя в исходе)
SCRIPTED = [
    (ZoneShell(), "shell", {"channel_port": CHANNEL_PORT}, "shell"),
    (ZoneStore(size_mb=64), "store_mount", {"size_mb": 64}, "store"),
    (ZoneStore(), "store_mount", {"size_mb": 0}, "store"),
    (ZoneServe(webhook_port=443), "serve", {"webhook_port": 443}, "serve"),         # type: ignore[arg-type]
    (ZoneServe(webhook_port=None), "serve", {"webhook_port": None}, "serve"),
    (ZoneRelay(to="203.0.113.5:51820"), "relay", {"to": "203.0.113.5:51820"}, "relay"),
    (ZoneRelayFlush(), "relay_flush", {}, "relay_flush"),
    (ZoneTeardown(), "teardown", {}, "teardown"),
    (ZoneWipe(), "wipe", {}, "wipe"),
]


@pytest.mark.parametrize("act, host_op, extra, name", SCRIPTED,
                         ids=[f"{type(a).__name__}-{i}" for i, (a, *_r) in enumerate(SCRIPTED)])
def test_a_scripted_action_calls_the_host_with_the_zone_nets(rig, act, host_op, extra, name):
    rig.set(host_op, ())
    assert rig.zone.execute(act, "in:ep1:1:0") == ok(name)
    (call,) = rig.calls(host_op)
    assert call["nets"] == rig.zone.nets(), "действие исполнено не с подсетями из настроек"
    for key, value in extra.items():
        assert call[key] == value, f"{host_op}: {key} не из действия"


@pytest.mark.parametrize("act, host_op, extra, name", SCRIPTED[:1] + SCRIPTED[5:6])
def test_warnings_of_the_executor_ride_the_success(rig, act, host_op, extra, name):
    """Предупреждения службы хоста — в исходе, не отказом."""
    rig.set(host_op, ("tg_veth", "no_conntrack"))
    assert rig.zone.execute(act, "k1") == ok(name, ("tg_veth", "no_conntrack"))


@pytest.mark.parametrize("end, why", [("refused", "nft_rejected"), ("timeout", "")])
def test_a_refusal_of_the_executor_is_zone_failed_with_its_code(rig, end, why):
    rig.fail("teardown", ZoneRefused(end, why, "DUMMY tail"))
    out = rig.zone.execute(ZoneTeardown(), "k1")
    assert out.kind == EV_FAILED
    assert out.body == ZoneFailed(op="teardown", end=end, why=why, detail="DUMMY tail"), \
        "отказ исполнителя без кода — автомат не знает, что делать"


def test_a_refusal_of_the_host_service_is_zone_failed_host_with_its_code(rig):
    rig.fail("wipe", refusal("wipe", "busy", "job", "DUMMY"))
    out = rig.zone.execute(ZoneWipe(), "k1")
    assert out.kind == EV_FAILED
    assert out.body == ZoneFailed(op="wipe", end="host", code="busy", why="job", detail="DUMMY")


# ── гостевой экземпляр ───────────────────────────────────────────────────────
def test_guest_start_fits_store_and_memory_first(rig):
    """Сначала хранилище и потолок памяти по базе, с которой гость стартует, потом старт."""
    order: list[str] = []
    rig.set("guest_sizes", GuestSizes(db=8 * MIB, rep=0, rep_db=0))
    rig.set_with("store_mount", lambda nets, size_mb: order.append("store_mount") or ())
    rig.set_with("guest_mem", lambda nets, memory_mb: order.append("guest_mem") or ())
    rig.set_with("guest_start", lambda: order.append("guest_start"))
    assert rig.zone.execute(ZoneGuestStart(db_bytes=40 * MIB), "k1") == ok("guest_start")
    assert order[-1] == "guest_start" and set(order[:-1]) == {"store_mount", "guest_mem"}, \
        "гость стартовал раньше потолка памяти"
    assert rig.calls("guest_mem")[-1]["memory_mb"] == guest_memory_mb(40 * MIB), "потолок не по реплике, что кладут"
    assert rig.calls("store_mount")[-1]["size_mb"] == store_mb(40 * MIB)


def test_a_failed_fit_still_starts_the_guest(rig):
    """Прежний потолок лучше неподнятого гостя."""
    rig.set("store_mount", ())
    rig.fail("guest_mem", ZoneRefused("refused", "no_unit"))
    rig.set("guest_start", None)
    assert rig.zone.execute(ZoneGuestStart(), "k1") == ok("guest_start")
    assert len(rig.calls("guest_start")) == 1


def test_a_guest_that_does_not_start_is_zone_failed(rig):
    rig.set("store_mount", ())
    rig.set("guest_mem", ())
    rig.fail("guest_start", refusal("guest_start", "failed", "start"))
    out = rig.zone.execute(ZoneGuestStart(), "k1")
    assert out == Event(EV_FAILED, ZoneFailed(op="guest_start", end="host", code="failed", why="start"))


def test_guest_stop(rig):
    rig.set("guest_stop", None)
    assert rig.zone.execute(ZoneGuestStop(), "k1") == ok("guest_stop")
    assert len(rig.calls("guest_stop")) == 1
    rig.fail("guest_stop", refusal("guest_stop", "failed", "stop"))
    assert rig.zone.execute(ZoneGuestStop(), "k2").body == ZoneFailed(op="guest_stop", end="host", code="failed",
                                                                      why="stop")


@pytest.mark.parametrize("name", ["tg_take", "tg_pool.json"])
def test_guest_put_lays_the_named_file(rig, name):
    rig.set("guest_put", None)
    assert rig.zone.execute(ZoneGuestPut(name=name), "k1") == ok("guest_put")
    assert [c["name"] for c in rig.calls("guest_put")] == [name], "гостю положен не тот файл"


def test_the_snapshot_file_is_the_replica_accepted_by_released(rig):
    rig.set("guest_put", None)
    assert rig.zone.execute(ZoneGuestPut(name="rep.bin"), "k1") == ok("guest_put")
    (call,) = rig.calls("guest_put")
    assert call["data"] == M.REPLICA, "гостю положен не тот снимок"


@pytest.mark.parametrize("blob", [None, b""], ids=["none", "empty"])
def test_no_accepted_replica_is_zone_failed_without_the_host(rig, blob):
    """Снимка у приёма нет — гостю класть нечего: отказ кодом, служба хоста не зовётся."""
    rig.replica[0] = blob
    rig.set("guest_put", None)
    out = rig.zone.execute(ZoneGuestPut(name="rep.bin"), "k1")
    assert out == Event(EV_FAILED, ZoneFailed(op="guest_put", end="refused", why="no_replica"))
    assert not rig.calls("guest_put")


def test_the_telegram_pool_file_carries_core_and_learned_networks(rig):
    rig.set("guest_put", None)
    rig.zone.execute(ZoneGuestPut(name="tg_pool.json"), "k1")
    (call,) = rig.calls("guest_put")
    assert sorted(json.loads(call["data"])["pool"]) == sorted([*M.TG.core, *M.TG.learned])


def test_a_guest_file_that_is_not_written_is_zone_failed(rig):
    rig.fail("guest_put", refusal("guest_put", "failed", "write"))
    out = rig.zone.execute(ZoneGuestPut(name="tg_take"), "k1")
    assert out.body == ZoneFailed(op="guest_put", end="host", code="failed", why="write")


# ── пакеты зоны ──────────────────────────────────────────────────────────────
def test_tools_installs_only_the_missing_packages(rig):
    rig.set("plan", replace(PLAN_OK, conntrack=False))
    rig.set("install_tools", ())
    assert rig.zone.execute(ZoneTools(names=("dnsmasq", "conntrack")), "k1") == ok("tools")
    assert [tuple(c["names"]) for c in rig.calls("install_tools")] == [("conntrack",)], \
        "поставлен пакет, который уже есть"


def test_tools_with_nothing_missing_runs_no_install(rig):
    rig.set("install_tools", ())
    assert rig.zone.execute(ZoneTools(names=("dnsmasq",)), "k1") == ok("tools")
    assert not rig.calls("install_tools"), "apt-get запущен, когда ставить нечего"


def test_a_failed_install_is_zone_failed_with_its_code(rig):
    rig.set("plan", replace(PLAN_OK, dnsmasq=False))
    rig.fail("install_tools", ZoneRefused("refused", "pkg_install", "DUMMY apt tail"))
    out = rig.zone.execute(ZoneTools(names=("dnsmasq",)), "k1")
    assert out.body == ZoneFailed(op="tools", end="refused", why="pkg_install", detail="DUMMY apt tail")


# ── снятие сторон линков ─────────────────────────────────────────────────────
def test_links_drop_removes_every_side_and_its_record(rig):
    rig.set("link_put", True)
    rig.set("shell", ())
    rig.set("link_del", True)
    rig.zone.links_put([ask(1), ask(2)])
    assert rig.zone.execute(ZoneLinksDrop(), "pair:ep:1:0") == ok("links_drop")
    assert sorted(c["iface"] for c in rig.calls("link_del")) == sorted([M.side_iface(1), M.side_iface(2)])
    assert rig.zone.sides() == () and rig.zone.link_ports() == ()
    rig.rebuild()
    assert rig.zone.sides() == (), "rsv_guest_links пережил удаление пары"


def test_links_drop_without_sides_is_a_success(rig):
    rig.set("link_del", False)
    assert rig.zone.execute(ZoneLinksDrop(), "k1") == ok("links_drop")


# ── идемпотентность по ключу ─────────────────────────────────────────────────
def test_a_repeated_key_does_not_call_the_host_again(rig):
    rig.set("teardown", ("tg_veth",))
    first = rig.zone.execute(ZoneTeardown(), "in:ep1:4:0")
    again = rig.zone.execute(ZoneTeardown(), "in:ep1:4:0")
    assert again == first, "повтор под тем же ключом дал другой исход"
    assert len(rig.calls("teardown")) == 1, "повтор под тем же ключом снова позвал скрипт зоны"


def test_a_repeated_key_after_a_restart_does_not_call_the_host_again(rig):
    rig.set("serve", ())
    first = rig.zone.execute(ZoneServe(webhook_port=443), "in:ep1:5:0")     # type: ignore[arg-type]
    rig.rebuild()
    again = rig.zone.execute(ZoneServe(webhook_port=443), "in:ep1:5:0")     # type: ignore[arg-type]
    assert again == first
    assert len(rig.calls("serve")) == 1, "после перезапуска действие под тем же ключом исполнено второй раз"


def test_another_key_runs_again(rig):
    rig.set("relay_flush", ())
    rig.zone.execute(ZoneRelayFlush(), "in:ep1:6:0")
    rig.zone.execute(ZoneRelayFlush(), "in:ep1:7:0")
    assert len(rig.calls("relay_flush")) == 2


def test_a_failed_key_is_not_run_twice_either(rig):
    rig.fail("wipe", ZoneRefused("refused", "nft_rejected"))
    first = rig.zone.execute(ZoneWipe(), "pair:ep:2:0")
    again = rig.zone.execute(ZoneWipe(), "pair:ep:2:0")
    assert again == first and len(rig.calls("wipe")) == 1


# ── tools_install: в фоне, срыв — событием ──────────────────────────────────
def test_tools_install_answers_at_once_and_installs_in_the_background(rig):
    entered, release, done = threading.Event(), threading.Event(), threading.Event()

    def install(names):
        entered.set()
        release.wait(10)
        done.set()
        return ()
    rig.set_with("install_tools", install)
    rig.zone.tools_install(("dnsmasq",))
    assert not done.is_set(), "вызывающий ждал установку пакетов"
    release.set()
    assert entered.wait(10), "установка пакетов так и не началась"
    assert done.wait(10)
    assert [tuple(c["names"]) for c in rig.calls("install_tools")] == [("dnsmasq",)]


def test_a_failed_background_install_is_told_once(rig):
    told = threading.Event()
    real = rig.events.emit

    def emit(*a, **kw):
        out = real(*a, **kw)
        told.set()
        return out
    rig.events.emit = emit                                  # type: ignore[method-assign]
    rig.fail("install_tools", ZoneRefused("refused", "pkg_install", "DUMMY apt tail"))
    rig.zone.tools_install(("dnsmasq", "conntrack"))
    assert told.wait(10), "срыв установки пакетов зоны не сказан администратору"
    (ev,) = rig.events.of("evt_reservePair_zone_tools_failed")
    assert ev.fields.get("reason"), "событие срыва без кода причины"
