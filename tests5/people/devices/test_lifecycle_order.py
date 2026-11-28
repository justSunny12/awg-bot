"""Перечень исполнений `devices.Lifecycle` — в порядке слоёв роли (`roles.SERVER_ORDER`).

Цена ошибки: перечень расходится с порядком слоёв, и следующий исполнитель, которому понадобятся строки соседа
выше или ниже, полагается на порядок, которого нет; собранная роль сервера, договор порта и стенды называют разные
порядки — сборка роли ставит один, тесты проверяют другой.
"""
from __future__ import annotations

import importlib
import re

from awgbot.agent import roles
from awgbot.agent.devices import needs as devices_needs
from tests5.roles._make import assemble


def _executors() -> list[str]:
    """Модули сервера с исполнением `Lifecycle` в своих `serves.py` — в порядке `SERVER_ORDER`."""
    out = []
    for name in roles.SERVER_ORDER:
        path = f"awgbot.agent.{name}.serves"
        try:
            mod = importlib.import_module(path)
        except ModuleNotFoundError as e:
            if e.name != path:
                raise
            continue
        if isinstance(getattr(mod, "Lifecycle", None), type):
            out.append(name)
    return out


def test_the_executors_are_the_four_layers_with_device_rows():
    assert _executors() == ["blocks", "traffic", "slots", "routing"]


def test_the_assembled_server_hands_them_in_server_order(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch, role="server")
    places = [p for p in rig.places if p.label == "devices.lifecycle"]
    assert len(places) == 1, "место порта `devices.lifecycle` сборка создала не один раз"
    got = [type(x).__module__.removeprefix("awgbot.agent.").removesuffix(".serves") for x in places[0].get()]
    assert got == _executors(), "собранная роль ставит исполнения не в порядке слоёв"


def test_the_port_contract_names_them_in_server_order():
    doc = devices_needs.Lifecycle.__doc__ or ""
    assert re.findall(r"`(\w+)/serves\.py`", doc) == _executors()


def test_there_is_no_lifecycle_list_on_the_gateway():
    assert "devices" not in roles.GATEWAY_ORDER


def test_devices_call_the_executors_in_server_order(w):
    order = [f"{n}.Lifecycle" for n in _executors()]
    p = w.user(700)
    d = w.dev(p)
    assert [n for n, _ in w.life.of("device_born")] == order
    w.devices.remove(d)
    assert [n for n, _ in w.life.of("device_leaving")] == order
