"""Порты slots: состав портов к верхним и поставщиков чужой формы по договору; исполнения портов нижних
(`devices.Reserved`, `configs.Lan`) — над чтениями договора слотов.

Цена ошибки: порт снова несёт возможности шлюза (`caps`) и соседи решают по прежней форме; `Filter` снова
спрашивает «адреса входа администратора», которых у слотов нет; адрес устройства администратора, которому ещё
доверяет шлюз, выдаётся другому устройству (шлюз пускает чужого в свою обвязку); конфиг устройства
администратора получает адреса в туннеле при выключенном пространстве.
"""
from __future__ import annotations

import inspect
import typing

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import FeedsHeld
from tests5.kit import fake

from .._make import slots_lan, slots_reserved
from .._pipe import wait


def _methods(proto: type) -> dict[str, list[str]]:
    return {n: list(inspect.signature(fn).parameters)[1:]
            for n, fn in inspect.getmembers(proto, inspect.isfunction) if not n.startswith("_")}


@pytest.mark.parametrize("proto, want", [
    (slots_api.Traffic, {"active": [], "release": ["slot"], "mark": [], "on": []}),
    (slots_api.Policy, {"put": ["route"]}),
    (slots_api.Filter, {"refresh": [], "enabled": []}),
    (slots_api.Releases, {"running": [], "in_flight": [], "for_join": []}),
    (slots_api.Sections, {"of": ["slot"]}),
    (slots_api.Rider, {"opened": ["slot", "version"], "word": ["slot", "msg"], "snapshot": ["slot", "snap"],
                       "closed": ["slot"]}),
    (slots_api.ForeignSession, {"send": ["kind", "body"], "recv": ["timeout_s"], "close": []}),
    (slots_api.ForeignHello, {"take": ["slot", "hello", "session"]}),
    (slots_api.ForeignUpdate, {"can": ["slot"], "start": ["slot"]}),
])
def test_port_composition(proto, want):
    """Возможностей шлюза в портах нет (`Sections.of(slot)`, `Rider.opened(slot, version)`); у `Filter` нет
    `allow`."""
    assert _methods(proto) == want, f"порт {proto.__name__} не по договору"


def test_the_rider_families_are_upd_quorum_restore_and_the_transitional_u42():
    hints = typing.get_type_hints(slots_api.Rider)
    assert set(typing.get_args(hints["family"])) == {"upd", "quorum", "restore", "u42"}


def test_a_foreign_session_says_when_it_opened():
    assert "opened_at" in typing.get_type_hints(slots_api.ForeignSession)


def test_the_traffic_port_answers_a_slot_or_none():
    hints = typing.get_type_hints(slots_api.Traffic.active)
    assert set(typing.get_args(hints["return"])) >= {type(None)}


def test_the_sections_answer_a_body_and_its_print_by_section_name():
    hints = typing.get_type_hints(slots_api.Sections.of)
    assert "Mapping" in str(hints["return"]) and "tuple" in str(hints["return"])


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


def test_feeds_held_form():
    assert {f for f in FeedsHeld.__dataclass_fields__} == {"hash", "at", "checked_at"}
