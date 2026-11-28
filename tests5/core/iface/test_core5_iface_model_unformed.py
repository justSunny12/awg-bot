"""`iface`: модель интерфейса сервера на диске не по форме этого выпуска — как её нет.

Откат между выпусками 5.x или оборванная запись оставляют файл модели, который этот код не разбирает. Держаться его
некуда: все правки интерфейса идут через модель. Такая модель принимается заново из конфига (он собран из неё
целиком, с пирами), строкой журнала раз на интерфейс; конфига нет — интерфейса нет, как без модели. Сбой чтения с
диска — по-прежнему `failed{read}`: он не повод переписывать модель.

Цена ошибки: после отката все правки интерфейса сервера (выдача и отзыв устройств) отказывают `failed{read}`
насовсем — до ручной уборки каталога состояния.
"""
from __future__ import annotations

import json
import logging

from tests5.core.iface import _make as mk
from tests5.kit.core import outcome

CONF = f"{mk.AWG_DIR}/awg0.conf"
MODEL = f"{mk.CORE_STATE}/iface/awg0.json"
P1 = (mk.key(1), mk.PSK, "192.0.2.2/32")
P2 = (mk.key(2), None, "192.0.2.3/32")


def _start(core_system, core_as):
    mk.server(core_system, text=mk.conf_text(port=41000, peers=[P1, P2]))
    agent = core_as("agent")
    mk.model(core_system, agent)                       # модель принята из конфига и лежит на диске
    return agent


def _told(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records
            if r.name == "awgbot.core" and r.levelno == logging.WARNING and r.args == ("awg0",)]


def test_a_model_of_another_form_is_taken_again_from_the_config_with_its_peers(core_system, core_as, caplog):
    agent = _start(core_system, core_as)
    core_system.file(MODEL, json.dumps({"format": 99, "priv": mk.SERVER_PRIV}), 0o600)
    caplog.set_level(logging.INFO, logger="awgbot.core")
    assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(3, "192.0.2.4/32")) is True
    img = mk.model(core_system, agent)
    assert sorted(p.pub for p in img.peers) == sorted([mk.key(1), mk.key(2), mk.key(3)]), img
    assert img.port == 41000 and img.priv == mk.SERVER_PRIV, img
    assert json.loads(core_system.read(MODEL))["format"] != 99, "модель не переписана в форме этого выпуска"
    assert len(_told(caplog)) == 1, [r.getMessage() for r in caplog.records]


def test_the_journal_tells_of_an_unformed_model_once_per_interface(core_system, core_as, caplog):
    agent = _start(core_system, core_as)
    caplog.set_level(logging.INFO, logger="awgbot.core")
    for _ in range(2):
        core_system.file(MODEL, "{\"format\": 1, \"priv\"", 0o600)     # оборванная запись
        assert agent.call("iface.peer_put", iface="awg0", peer=mk.peer(3, "192.0.2.4/32")) is not None
        assert sorted(p.pub for p in mk.model(core_system, agent).peers) == sorted([mk.key(1), mk.key(2), mk.key(3)])
    told = _told(caplog)
    assert told and sum(r.msg == told[0].msg for r in caplog.records) == 1, [r.getMessage() for r in told]


def test_an_unformed_model_without_a_config_is_no_interface_as_without_a_model(core_system, core_as):
    agent = _start(core_system, core_as)
    core_system.path(CONF).unlink()
    core_system.file(MODEL, json.dumps({"format": 99}), 0o600)
    unformed = agent.refused("iface.params", iface="awg0")
    core_system.path(MODEL).unlink()
    absent = agent.refused("iface.params", iface="awg0")
    assert (unformed.name, unformed.data.get("why")) == (absent.name, absent.data.get("why")), (unformed, absent)


def test_a_model_not_read_from_disk_is_still_failed_read_and_the_config_is_not_touched(core_system, core_as):
    agent = _start(core_system, core_as)
    before = core_system.read(CONF)
    core_system.path(MODEL).unlink()
    core_system.path(MODEL).mkdir()                    # сбой чтения, а не чужая форма
    outcome.assert_refusal(agent.refused("iface.params", iface="awg0"), "failed", "read")
    assert core_system.read(CONF) == before
