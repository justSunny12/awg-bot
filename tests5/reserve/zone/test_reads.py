"""Чтения гостевой зоны (`reserve/zone`): подсети из настроек, план, нехватка, состояние, живость, размеры базы гостя,
потолок памяти, недостающие пакеты, разделы файервола.

Цена ошибки: отказ службы хоста, прочитанный как «зоны нет» или «плана нет», — резерв объявляет себя готовым без зоны
либо снимает живую зону, а сверка файервола собирает таблицу без зоны и рвёт пользователей второго сервера; память,
которую не удалось прочитать, читается как «не хватает» — направление «ко мне» закрыто без причины; подсети зоны,
закэшированные при старте, расходятся со скриптом зоны после смены настроек; потолок памяти гостя ниже его веса —
гость замирает на MemoryHigh, пользователи второго сервера здесь без бота.
"""
from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from awgbot.agent.channels.telegram.model import Networks
from awgbot.agent.firewall.api import FactsUnknown
from awgbot.agent.reserve.zone.model import TOOLS, Shortage, ZoneRefused
from awgbot.core.zone.model import GuestSizes, Netmap, ZoneLive, ZoneNets, guest_memory_mb, guest_need_mb, store_mb
from tests5.reserve.zone import _make as M
from tests5.reserve.zone._make import MIB, PLAN_OK, RF_TABLE, TG, refusal, zone_state


@pytest.fixture
def rig(tmp_path) -> M.Rig:
    return M.make(tmp_path)


# ── nets ─────────────────────────────────────────────────────────────────────
def test_nets_are_the_settings_of_the_zone_and_the_routing_table(rig):
    """Подсети veth, пул и таблица РФ-доступа — ровно из настроек (умолчания объявлений резерва и routing)."""
    nets = rig.zone.nets()
    assert nets == ZoneNets(zone_cidr="169.254.77.0/30", rf_cidr="169.254.77.4/30", tg_cidr="169.254.77.8/30",
                            pool="169.254.96.0/19", rf_table=RF_TABLE), \
        "подсети зоны не из настроек — скрипт зоны и агент разойдутся"


def test_nets_are_read_on_every_call_not_cached_at_start(rig):
    """Сменили подсеть зоны — следующий вызов отдаёт новую (скрипт зоны и агент не расходятся при смене умолчаний)."""
    rig.zone.nets()
    rig.conf.change("reserve.zone_cidr", "169.254.78.0/30")
    rig.routing.reset("table").answer("table", 120)
    nets = rig.zone.nets()
    assert nets.zone_cidr == "169.254.78.0/30", "подсеть зоны закэширована со старта"
    assert nets.rf_table == 120, "таблица РФ-доступа закэширована со старта"


@pytest.mark.parametrize("pool", ["2001:db8::/64", "not-a-net", ""])
def test_a_pool_that_is_not_ipv4_falls_back_to_the_default(tmp_path, pool):
    rig = M.make(tmp_path, {"reserve.zone_pool": pool})
    assert rig.zone.nets().pool == "169.254.96.0/19", "пул не IPv4 ушёл скрипту зоны вместо умолчания"


def test_a_bad_pool_is_one_journal_line_per_value(tmp_path, caplog):
    """Строка журнала — один раз на значение, а не на каждый вызов (`nets()` зовут на каждом такте)."""
    rig = M.make(tmp_path, {"reserve.zone_pool": "2001:db8::/64"})
    caplog.set_level(logging.DEBUG)
    rig.zone.nets()
    first = len([r for r in caplog.records if r.levelno >= logging.WARNING])
    for _ in range(3):
        rig.zone.nets()
    again = len([r for r in caplog.records if r.levelno >= logging.WARNING])
    assert first >= 1, "плохой пул молча заменён умолчанием"
    assert again == first, "строка журнала о том же пуле на каждом вызове"
    rig.conf.change("reserve.zone_pool", "not-a-net")
    rig.zone.nets()
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) > again, \
        "новое плохое значение не сказано журналу"


# ── plan / state / live ──────────────────────────────────────────────────────
def test_plan_is_the_answer_of_the_host_for_the_current_nets(rig):
    assert rig.zone.plan() == PLAN_OK
    assert rig.calls("plan")[-1]["nets"] == rig.zone.nets(), "план спрошен не для подсетей из настроек"


def test_an_unread_plan_is_none_not_an_empty_plan(rig):
    rig.fail("plan", refusal("plan", "failed", "output"))
    assert rig.zone.plan() is None, "отказ службы хоста прочитан как план"


def test_state_passes_the_written_state_through(rig):
    st = zone_state(phase="serving", zone=True, iface="awg0", ports=(51820,))
    rig.set("state", st)
    assert rig.zone.state() == st


def test_a_never_raised_zone_is_an_empty_phase_not_none(rig):
    """Зоны не поднимали — `phase = ""`: это факт, а не «не узнать»."""
    got = rig.zone.state()
    assert got is not None and got.phase == "", "зона, которой не было, прочитана как «не узнать»"


def test_an_unread_state_is_none_not_no_zone(rig):
    rig.fail("state", refusal("state", "failed", "read"))
    assert rig.zone.state() is None, "файл состояния не прочитан, а зона объявлена отсутствующей"


def test_live_is_the_answer_of_the_host_and_none_when_it_is_silent(rig):
    live = ZoneLive(zone=True, tg=True, store=True, guest=False, rep=True)
    rig.set("live", live)
    assert rig.zone.live() == live
    assert rig.calls("live")[-1]["nets"] == rig.zone.nets()
    rig.fail("live", refusal("live", "unavailable", "connect"))
    assert rig.zone.live() is None, "молчание службы хоста прочитано как «зоны нет»"


# ── lack ─────────────────────────────────────────────────────────────────────
def test_nothing_lacking_is_none(rig):
    assert rig.zone.lack(10 * MIB) is None


def test_an_unread_plan_is_the_plan_shortage(rig):
    rig.fail("plan", refusal("plan", "failed", "output"))
    assert rig.zone.lack(0) == Shortage(why="plan"), "непрочитанный план — не «хватает всего»"


@pytest.mark.parametrize("field, why", [("dnsmasq", "dnsmasq"), ("python", "python")])
def test_a_missing_package_is_its_shortage(rig, field, why):
    rig.set("plan", replace(PLAN_OK, **{field: False}))
    assert rig.zone.lack(0) == Shortage(why=why)


def test_no_free_webhook_port_is_its_shortage(rig):
    rig.set("plan", replace(PLAN_OK, webhook_port=None))
    assert rig.zone.lack(0) == Shortage(why="webhook_port")


def test_not_enough_memory_names_both_numbers(rig):
    db = 40 * MIB
    need = guest_need_mb(db)
    rig.health.reset("memory").answer("memory", (need - 1) * MIB)
    assert rig.zone.lack(db) == Shortage(why="memory", need_mb=need, free_mb=need - 1), \
        "нехватка памяти без чисел «нужно» и «есть»"


def test_just_enough_memory_is_no_shortage(rig):
    db = 40 * MIB
    rig.health.reset("memory").answer("memory", guest_need_mb(db) * MIB)
    assert rig.zone.lack(db) is None


def test_memory_that_is_not_read_is_no_shortage(rig):
    """Не узнать — памятью не отказывает: направление не закрывается без причины."""
    rig.health.reset("memory").answer("memory", None)
    assert rig.zone.lack(3000 * MIB) is None


def test_a_plan_shortage_goes_before_memory(rig):
    rig.set("plan", replace(PLAN_OK, dnsmasq=False))
    rig.health.reset("memory").answer("memory", MIB)
    assert rig.zone.lack(40 * MIB) == Shortage(why="dnsmasq")


# ── guest_db / fit ───────────────────────────────────────────────────────────
def test_guest_db_is_the_largest_of_store_snapshot_and_extra(rig):
    rig.set("guest_sizes", GuestSizes(db=5 * MIB, rep=9 * MIB, rep_db=9 * MIB))
    assert rig.zone.guest_db() == 9 * MIB, "база снимка больше базы хранилища, а взята меньшая"
    assert rig.zone.guest_db(12 * MIB) == 12 * MIB, "реплика, которую кладут сейчас, не учтена"
    rig.set("guest_sizes", GuestSizes(db=20 * MIB, rep=0, rep_db=0))
    assert rig.zone.guest_db(12 * MIB) == 20 * MIB


def test_unread_sizes_give_extra(rig):
    rig.fail("guest_sizes", refusal("guest_sizes", "failed", "read"))
    assert rig.zone.guest_db(7 * MIB) == 7 * MIB
    assert rig.zone.guest_db() == 0


def test_fit_mounts_the_store_and_sets_the_memory_ceiling_by_the_base(rig):
    db = 64 * MIB
    rig.set("guest_sizes", GuestSizes(db=db, rep=0, rep_db=0))
    rig.set("store_mount", ())
    rig.set("guest_mem", ())
    assert rig.zone.fit() == guest_memory_mb(db), "ответ — не потолок памяти по базе"
    assert [c["size_mb"] for c in rig.calls("store_mount")] == [store_mb(db)], "хранилище не по базе гостя"
    assert [c["memory_mb"] for c in rig.calls("guest_mem")] == [guest_memory_mb(db)], "потолок памяти не по базе"


def test_fit_takes_the_replica_being_put_when_it_is_larger(rig):
    rig.set("guest_sizes", GuestSizes(db=MIB, rep=0, rep_db=0))
    rig.set("store_mount", ())
    rig.set("guest_mem", ())
    assert rig.zone.fit(300 * MIB) == guest_memory_mb(300 * MIB)


@pytest.mark.parametrize("op", ["store_mount", "guest_mem"])
def test_a_failed_fit_is_zero_and_does_not_raise(rig, op):
    """Сбой — строка журнала и 0: прежний потолок остаётся, старт гостя идёт."""
    rig.set("store_mount", ())
    rig.set("guest_mem", ())
    rig.fail(op, ZoneRefused("refused", "mem_write"))
    assert rig.zone.fit(MIB) == 0


def test_a_fit_refused_by_the_host_service_is_zero(rig):
    rig.set("store_mount", ())
    rig.fail("guest_mem", refusal("guest_mem", "unavailable", "connect"))
    assert rig.zone.fit(MIB) == 0


# ── tools_missing ────────────────────────────────────────────────────────────
def test_tools_missing_reads_the_plan(rig):
    assert rig.zone.tools_missing() == ()
    rig.set("plan", replace(PLAN_OK, conntrack=False))
    assert rig.zone.tools_missing() == ("conntrack",)
    rig.set("plan", replace(PLAN_OK, dnsmasq=False, conntrack=False))
    assert set(rig.zone.tools_missing()) == set(TOOLS)


def test_an_unread_plan_names_no_tools_to_install(rig):
    """План не прочитан — пусто: ставить нечего называть (не «всё есть» и не «ставить всё»)."""
    rig.fail("plan", refusal("plan", "failed", "output"))
    assert rig.zone.tools_missing() == ()


# ── разделы файервола ────────────────────────────────────────────────────────
@pytest.mark.parametrize("phase", ["", "idle"])
def test_no_zone_phase_is_no_zone_section(rig, phase):
    rig.set("state", zone_state(phase=phase))
    assert rig.zone.fw_zone() is None


@pytest.mark.parametrize("phase", ["taking", "serving", "relay"])
def test_the_zone_section_carries_its_phase_and_clone_ports(rig, phase):
    over = dict(phase=phase, zone=True, iface="awg0", ifaces=("awg0",), ports=(51820,), webhook_port=443,
                zone_cidr="169.254.77.0/30", zone_rf_cidr="169.254.77.4/30")
    if phase == "relay":
        over["relay_to"] = "203.0.113.5:51820"
    rig.set("state", zone_state(**over))
    sec = rig.zone.fw_zone()
    assert sec is not None and sec.phase == phase, "зона в своей фазе не дала раздела таблицы"
    assert tuple(sec.udp_ports) == (51820,), "порты клонов не в разделе — пользователи второго сервера отрезаны"
    if phase == "relay":
        assert (sec.relay_host4, sec.relay_port) == ("203.0.113.5", 51820), "пересылка хвоста не в разделе"


def test_the_serving_section_carries_the_netmap_pool_and_the_telegram_pool(rig):
    """Пул устройств основы — блоки NETMAP из состояния зоны; пул Telegram порта вебхука — сети `core` и `learned`
    без пересечений (выход `out` туда не входит)."""
    netmap = (Netmap(net="10.8.0.0/24", block="169.254.96.0/24"), Netmap(net="10.9.0.0/24", block="169.254.97.0/24"))
    rig.set("state", zone_state(phase="serving", zone=True, iface="awg0", ifaces=("awg0",), ports=(51820,),
                                webhook_port=443, netmap=netmap))
    rig.telegram.reset("networks").answer("networks", Networks(core=("203.0.113.0/24",),
                                                               learned=("203.0.113.64/26", "198.51.100.0/26"),
                                                               out=("192.0.2.0/24",)))
    sec = rig.zone.fw_zone()
    assert sec is not None
    assert list(sec.pool4) == ["169.254.96.0/24", "169.254.97.0/24"], "пул NETMAP не из состояния зоны"
    assert sorted(sec.tg_pool4) == ["198.51.100.0/26", "203.0.113.0/24"], "пул Telegram не из core и learned"
    assert sec.webhook_port == 443


def test_a_taking_section_has_the_pool_but_no_telegram_pool(rig):
    netmap = (Netmap(net="10.8.0.0/24", block="169.254.96.0/24"),)
    rig.set("state", zone_state(phase="taking", zone=True, iface="awg0", ifaces=("awg0",), ports=(51820,),
                                webhook_port=443, netmap=netmap))
    sec = rig.zone.fw_zone()
    assert sec is not None and list(sec.pool4) == ["169.254.96.0/24"]
    assert tuple(sec.tg_pool4) == () and sec.webhook_port is None, "вебхук гостя открыт до обслуживания"


def test_an_unread_zone_state_stops_the_table_build(rig):
    rig.fail("state", refusal("state", "failed", "read"))
    with pytest.raises(FactsUnknown):
        rig.zone.fw_zone()


def test_the_telegram_exit_section_needs_the_veth_and_known_networks(rig):
    rig.set("state", zone_state(phase="serving", zone=True, tg=True, zone_tg_cidr="169.254.77.8/30"))
    sec = rig.zone.fw_tg()
    assert sec is not None, "выход шлюзов основы в Telegram не в таблице"
    assert sec.net4 == "169.254.77.8/30"
    known = set(TG.core) | set(TG.learned) | set(TG.out)
    assert sec.out4 and set(sec.out4) <= known, "выход в Telegram не по сетям Telegram"


def test_no_telegram_veth_is_no_telegram_section(rig):
    rig.set("state", zone_state(phase="serving", zone=True, tg=False))
    assert rig.zone.fw_tg() is None


def test_unknown_telegram_networks_are_no_telegram_section(rig):
    rig.set("state", zone_state(phase="serving", zone=True, tg=True, zone_tg_cidr="169.254.77.8/30"))
    rig.telegram.reset("networks").answer("networks", Networks(core=(), learned=(), out=()))
    assert rig.zone.fw_tg() is None


def test_an_unread_state_stops_the_telegram_section_too(rig):
    rig.fail("state", refusal("state", "failed", "read"))
    with pytest.raises(FactsUnknown):
        rig.zone.fw_tg()
