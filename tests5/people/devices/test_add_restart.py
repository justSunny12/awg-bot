"""Новое устройство, пока переезд ждёт перезапуска службы, — `busy{why: restart}`: пройдёт само.

Цена ошибки: ответ `failed` хранится под ключом повтора — повтор того же нажатия после перезапуска получает прежний
отказ вместо устройства; бот показывает «не вышло» там, где достаточно подождать.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Relocating
from awgbot.agent.serve import ACTORS, CLASSES
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import RemoteError
from awgbot.proto.idem import MemoryIdem
from awgbot.proto.transport.inproc import InProc


def _client(w) -> InProc:
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"bot"}), actor_rules=ACTORS, idem=MemoryIdem())
    disp.add("devices", devices_api.Api, w.devices, clients={"devices.add": CLASSES}, only=frozenset({"add"}))
    return InProc(disp, client="bot", part="bot", via="agent")


def test_an_add_while_the_restart_is_pending_is_busy_and_the_same_key_after_it_adds(w):
    p = w.user(700)
    client = _client(w)
    w.window.restart_pending()
    with w.as_(700), pytest.raises(RemoteError) as e:
        client.call("devices.add", {"profile": p, "name": "Phone"}, actor="telegram:700", idem="k-add")
    assert (e.value.name, e.value.data) == ("busy", {"why": "restart"}), e.value
    assert w.devices.wire() == [], "запись легла до перезапуска"
    w.window.state = Relocating(open=False, show_new=False, restart_pending=False)      # служба перезапущена
    with w.as_(700):
        got, _ = client.call("devices.add", {"profile": p, "name": "Phone"}, actor="telegram:700", idem="k-add")
    assert got["name"] == "Phone", got
    assert len(w.devices.wire()) == 1, "повтор под тем же ключом не завёл устройство"
