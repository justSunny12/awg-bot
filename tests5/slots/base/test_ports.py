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
from awgbot.proto.types import Addr4, Net4
from tests5.kit import fake

from .._make import slots_lan, slots_reserved


def _methods(proto: type) -> dict[str, list[str]]:
    return {n: list(inspect.signature(fn).parameters)[1:]
            for n, fn in inspect.getmembers(proto, inspect.isfunction) if not n.startswith("_")}


@pytest.mark.parametrize("proto, want", [
    (slots_api.Traffic, {"active": [], "release": ["slot"]}),
    (slots_api.Policy, {"put": ["route"]}),
    (slots_api.Filter, {"refresh": [], "enabled": []}),
    (slots_api.Releases, {"running": [], "for_join": []}),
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

def test_reserved_is_the_set_of_trusted_addresses():
    """`devices.Reserved()` — ровно `slots.trusted_addresses()`, множеством."""
    api = fake(slots_api.Api)
    api.answer("trusted_addresses", [Addr4("192.0.2.5"), Addr4("192.0.2.7"), Addr4("192.0.2.5")])
    assert slots_reserved(api)() == {"192.0.2.5", "192.0.2.7"}
    assert api.ops() == ["trusted_addresses"]


def test_reserved_is_empty_without_trusted_addresses():
    api = fake(slots_api.Api)
    api.answer("trusted_addresses", [])
    assert slots_reserved(api)() == set()


def test_reserved_reads_anew_on_each_call():
    """Адрес освобождается, когда шлюз перестал ему доверять: кэша у исполнения нет."""
    api = fake(slots_api.Api)
    api.answer("trusted_addresses", [Addr4("192.0.2.5")])
    api.answer("trusted_addresses", [])
    port = slots_reserved(api)
    assert port() == {"192.0.2.5"} and port() == set()


def test_the_lan_port_gives_the_tunnel_addresses_of_all_slots():
    api = fake(slots_api.Api)
    api.answer("lan_twins", [Net4("10.240.1.0/24"), Net4("10.240.2.0/24")])
    assert list(slots_lan(api).nets()) == ["10.240.1.0/24", "10.240.2.0/24"]
    assert api.ops() == ["lan_twins"]


def test_the_lan_port_is_empty_when_the_space_is_off():
    api = fake(slots_api.Api)
    api.answer("lan_twins", [])
    assert list(slots_lan(api).nets()) == []


def test_feeds_held_form():
    assert {f for f in FeedsHeld.__dataclass_fields__} == {"hash", "at", "checked_at"}
