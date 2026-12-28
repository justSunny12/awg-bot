"""Правила операций devices по договору, состав портов, пределы имени и пула адресов.

Цена ошибки: держатель переданного устройства переименовывает или передаёт его дальше; пользователь
переводит своё устройство в чужой профиль или перевыпускает ключи; ключи устройства уходят на провод и в
журнал действий; операция снятия «пир пропал» возвращается и стирает устройства, чей пир на миг пропал из
конфига; адрес `.1` (сервер) выдаётся устройству.
"""
from __future__ import annotations

import inspect

import pytest

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, Rule, table
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices import needs as devices_needs
from awgbot.agent.devices import model as devices_model
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of, secret_of


@pytest.fixture(scope="module")
def rules() -> dict[str, Rule]:
    return {k.split(".", 1)[1]: v for k, v in table({"devices": devices_api.Api}).items()}


OPS = ops_of(devices_api.Api, "devices")


@pytest.mark.parametrize("op, want", [
    ("get", Rule(roles=HANDS, owning="device", arg="device")),
    ("parties", Rule(roles=HANDS, owning="device", arg="device")),
    ("list", Rule(roles=USERS, owning="profile", arg="profile")),
    ("seats", Rule(roles=USERS, owning="profile", arg="profile")),
    ("lent", Rule(roles=USERS, owning="profile", arg="profile")),
    ("held", Rule(roles=HANDS, owning="self", arg="holder")),
    ("all", Rule(roles=ADMINS)),
    ("unassigned", Rule(roles=ADMINS)),
    ("unassigned_count", Rule(roles=ADMINS)),
    ("move_targets", Rule(roles=ADMINS)),
])
def test_reads(rules, op, want):
    assert rules[op] == want, f"devices.{op}: правило чтения не по договору"


@pytest.mark.parametrize("op, want", [
    ("add", Rule(roles=USERS, owning="profile", arg="profile", via=CHAT, target="profile")),
    ("remove", Rule(roles=HANDS, owning="device", arg="device", via=CHAT, target="device")),
    ("rename", Rule(roles=USERS, owning="owned", arg="device", via=CHAT, target="device")),
    ("handover", Rule(roles=USERS, owning="owned", arg="device", via=CHAT, target="device")),
    ("handover_regenerate", Rule(roles=USERS, owning="owned", arg="device", via=CHAT, target="device")),
    ("rekey", Rule(roles=ADMINS, arg="device", via=CHAT, target="device")),
    ("move", Rule(roles=ADMINS, arg="device", via=CHAT, target="device")),
])
def test_actions_come_from_the_chat(rules, op, want):
    """Держатель снимает переданное, но не переименовывает и не передаёт: это `owned`, не `device`."""
    assert rules[op] == want, f"devices.{op}: правило действия не по договору"


@pytest.mark.parametrize("op", ["of_profile", "owners", "wire", "pair", "secret", "admin_addresses",
                                "names", "remove_with_profile", "discard", "forget", "rehome", "quarantine", "gateway_put",
                                "admin_device", "twin_add", "twin_keep"])
def test_operations_for_modules_are_internal(rules, op):
    assert rules[op] == Rule(), f"devices.{op} открыта с провода"


def test_the_keys_are_a_secret_answer_and_nothing_else_is():
    """Ответ `secret` не идёт в журнал и на провод; прочие ответы ключей не несут."""
    assert secret_of(OPS["secret"]) is True
    assert [n for n, fn in OPS.items() if secret_of(fn)] == ["secret"]
    for cls in (devices_model.Device, devices_model.Wire, devices_model.Removed, devices_model.Moved):
        assert not {"private_key", "preshared_key"} & set(cls.__dataclass_fields__), f"{cls.__name__} несёт ключ"


def test_the_device_carries_no_block_or_routing_fields():
    """Блокировка и маршрутизация устройства — у своих модулей, не поля записи. Вернувшуюся снятую операцию (`lost`,
    `mask_put`, `claimed`, `donor`) ловят сверка исполнителя роли (`tests5/roles/test_server.py`) и проверка типов."""
    assert not {"blocked", "routing", "block_reason"} & set(devices_model.Device.__dataclass_fields__)


def test_devices_serve_the_server_but_not_the_gateway():
    assert set(devices_api.SERVED["server"]) == set(OPS)
    assert devices_api.SERVED["gateway"] == frozenset()


def _methods(proto: type) -> dict[str, list[str]]:
    return {n: list(inspect.signature(fn).parameters)[1:]
            for n, fn in inspect.getmembers(proto, inspect.isfunction) if not n.startswith("_")}


def test_the_lifecycle_port_has_born_moved_leaving_and_slot_left():
    assert _methods(devices_needs.Lifecycle) == {"device_born": ["device", "profile"],
                                               "device_moved": ["device", "donor", "why"],
                                               "device_leaving": ["device", "archive"], "slot_left": ["device"]}
    assert set(devices_model.Moving.__args__) == {"moved", "rehomed"}   # type: ignore[attr-defined]


def test_the_peering_port_puts_and_drops_peers_and_knows_lanes():
    assert _methods(devices_needs.Peering) == {"lanes": [], "prefix": ["iface"], "psk": ["iface"], "occupied": ["iface"],
                                             "put": ["iface", "pub", "psk", "address"], "drop": ["iface", "pub"]}


def test_the_failure_codes_include_issued_and_pool_full():
    assert {"issued", "pool_full", "gateway", "holder", "no_key", "other_donor"} <= \
        set(devices_model.Failed.__args__)                              # type: ignore[attr-defined]


def test_the_pool_settings_are_read_once_and_start_at_two_by_default():
    start, end = devices_model.IP_HOST_START, devices_model.IP_HOST_END
    assert (start.key, start.default, start.hot) == ("app.network.ip_host_start", 2, False)
    assert (end.key, end.default, end.hot) == ("app.network.ip_host_end", 254, False)
    assert devices_model.SETTINGS == (start, end)


def _decode(op: str, **args: object) -> dict[str, object]:
    return MethodCodec(OPS[op], owner="devices").decode_params(args)


@pytest.mark.parametrize("op, args", [("add", {"profile": 3}), ("rename", {"device": 3})])
def test_a_device_name_is_one_to_64_signs_on_the_wire(op, args):
    assert _decode(op, **args, name="ж" * 64)["name"] == "ж" * 64
    for bad in ("", "ж" * 65):
        with pytest.raises(ApiError) as e:
            _decode(op, **args, name=bad)
        assert e.value.name == "invalid", f"devices.{op}: имя {len(bad)} знаков прошло провод"
