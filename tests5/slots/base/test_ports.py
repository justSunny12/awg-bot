"""Порты slots: состав портов к верхним по договору; исполнения портов нижних
(`devices.Reserved`, `configs.Lan`, `notify.eventq.Sources`) — над чтениями договора слотов.

Цена ошибки: порт снова несёт возможности шлюза (`caps`) и соседи решают по прежней форме; `Filter` снова
спрашивает «адреса входа администратора», которых у слотов нет; адрес устройства администратора, которому ещё
доверяет шлюз, выдаётся другому устройству (шлюз пускает чужого в свою обвязку); конфиг устройства
администратора получает адреса в туннеле при выключенном пространстве.
"""
from __future__ import annotations

import inspect
import typing

import pytest

from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import needs as slots_needs
from awgbot.agent.slots.model import FeedsHeld
from tests5.kit import fake

from .._make import slots_lan, slots_reserved
from .._pipe import wait


def _methods(proto: type) -> dict[str, list[str]]:
    return {n: list(inspect.signature(fn).parameters)[1:]
            for n, fn in inspect.getmembers(proto, inspect.isfunction) if not n.startswith("_")}


@pytest.mark.parametrize("proto, want", [
    (slots_needs.Traffic, {"active": [], "release": ["slot"], "forget": ["slot"], "mark": [], "on": []}),
    (slots_needs.Policy, {"put": ["route"]}),
    (slots_needs.Filter, {"refresh": [], "enabled": []}),
    (slots_needs.Releases, {"running": [], "in_flight": [], "for_join": []}),
    (slots_needs.Rider, {"opened": ["slot", "version"], "word": ["slot", "msg"], "snapshot": ["slot", "snap"],
                       "closed": ["slot"]}),
])
def test_port_composition(proto, want):
    """Возможностей шлюза в портах нет (`Rider.opened(slot, version)`); у `Filter` нет
    `allow`."""
    assert _methods(proto) == want, f"порт {proto.__name__} не по договору"


def test_the_rider_families_are_upd_restore():
    hints = typing.get_type_hints(slots_needs.Rider.family.fget)
    assert set(typing.get_args(hints["return"])) == {"upd", "restore"}


def test_the_traffic_port_answers_a_slot_or_none():
    hints = typing.get_type_hints(slots_needs.Traffic.active)
    assert set(typing.get_args(hints["return"])) >= {type(None)}


# ── исполнения портов нижних (`slots/serves.py`) ─────────────────────────────
# Исполнения строятся только над `Api` своей сборки (`serves.py`): тест берёт настоящую сборку стенда.

def test_the_lower_ports_are_built_only_over_the_slots_of_this_assembly():
    """Над чужим объектом (подставным `Api`) исполнения не строятся: общее у них с исполнителем — его контекст."""
    from awgbot.agent.kernel.wiring import AssemblyError
    for make_port in (slots_reserved, slots_lan):
        with pytest.raises(AssemblyError):
            make_port(fake(slots_api.Api))


def test_reserved_is_empty_without_trusted_addresses(w):
    """Ни одного снимка шлюза — доверенных адресов нет."""
    w.usable_slot(1)
    assert slots_reserved(w.slots)() == set()


def test_reserved_is_the_set_of_trusted_addresses(w):
    """`devices.Reserved()` — ровно `slots.trusted_addresses()`, множеством: адреса устройств администратора из
    обвязки шлюза по его снимку (снимок принимает часть состояния шлюза)."""
    gw = w.usable_slot(1)
    conn, _ = w.session(1)
    conn.send(gw.snap(bundle={"admin_ips": "192.0.2.7 192.0.2.5 192.0.2.5", "lan_subnets": "", "lan_mode": "0",
                              "resolver": "", "peer_lan_nets": ""}))
    assert wait(lambda: w.slots.snapshot(1) is not None), "снимок шлюза не принят"
    port = slots_reserved(w.slots)
    assert port() == {"192.0.2.5", "192.0.2.7"} == set(w.slots.trusted_addresses())


def test_reserved_reads_anew_on_each_call(w):
    """Адрес освобождается, когда шлюз перестал ему доверять: кэша у исполнения нет — новый снимок без адреса."""
    gw = w.usable_slot(1)
    conn, _ = w.session(1)
    bundle = {"admin_ips": "192.0.2.5", "lan_subnets": "", "lan_mode": "0", "resolver": "", "peer_lan_nets": ""}
    conn.send(gw.snap(bundle=bundle))
    assert wait(lambda: w.slots.snapshot(1) is not None), "снимок шлюза не принят"
    port = slots_reserved(w.slots)
    assert port() == {"192.0.2.5"}
    conn.send(gw.snap(rev=2, bundle={**bundle, "admin_ips": ""}))
    assert wait(lambda: port() == set()), "адрес, которому шлюз больше не доверяет, всё ещё занят"


def test_the_lan_port_gives_the_tunnel_addresses_of_all_slots(w):
    """`configs.Lan.nets()` — ровно `slots.lan_twins()`: пространство адресов в туннеле целиком (одна сеть на все
    слоты) — выданный конфиг устройства не надо перевыпускать после правки подсетей шлюза."""
    w.usable_slot(1, lan=["192.168.60.0/24"])
    w.usable_slot(2, lan=["192.168.70.0/24"])
    nets = list(slots_lan(w.slots).nets())
    assert nets == list(w.slots.lan_twins()) and len(nets) == 1


def test_the_lan_port_is_empty_when_the_space_is_off(make):
    w = make(settings={"app.routing.lan_space": "8.0.0.0/12"})     # не частный диапазон — пространство негодно
    w.usable_slot(1, lan=["192.168.60.0/24"])
    assert list(slots_lan(w.slots).nets()) == []


def test_the_sources_port_names_the_gateway_of_a_slot_and_nothing_for_a_slot_that_is_gone(w):
    """`notify.eventq.Sources`: письмо и строка терминала называют шлюз — имя записи устройства, подпись места и
    момент заведения слота (строку, принятую раньше, сказал прежний шлюз этого номера)."""
    from awgbot.agent.slots import serves as slots_serves
    w.usable_slot(1, w.admin_device("Pi1"), label="dacha")
    w.usable_slot(2, w.admin_device("Pi2"))
    port = slots_serves.Sources(w.slots)
    made = (w.slots.get(1).created_at, w.slots.get(2).created_at)
    assert all(made)
    assert (port.name(1), port.name(2), port.name(3)) == (("Pi1", "dacha", made[0]), ("Pi2", "", made[1]), None)
    with pytest.raises(AssemblyError):
        slots_serves.Sources(fake(slots_api.Api))


def test_feeds_held_form():
    assert {f for f in FeedsHeld.__dataclass_fields__} == {"hash", "at", "checked_at"}
