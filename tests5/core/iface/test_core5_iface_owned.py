"""`iface`: интерфейс сервера — тот, у которого есть модель. Модель заводит задание `define` и первая операция
агента, назвавшая имя (`params`, `addrs`, `peer_put`, `peer_del`, `peer_renew`, `rebuild`, `restart`); `heads` и прочие чтения
её не заводят. Старт службы хоста обходит модели, а не каталог AWG: модель без конфига файла не воскрешает, файл
модели не по форме принимается заново из конфига.

Цена ошибки: конфиг каталога, которого агент не называл (туннель администратора, каскад на другой VPN), принят в
модель и пересобран — хуки, `Table = off` и широкие пиры пропадают, туннель ломается на следующем подъёме; конфиг,
стёртый руками, воскрешён стартом без слова агента.
"""
from __future__ import annotations

import json
import logging

import pytest

from awgbot.core.iface.model import DEFINE_S
from awgbot.core.job.model import WAIT_MAX

from tests5.core.iface import _make as mk

CONF = f"{mk.AWG_DIR}/awg0.conf"
MODEL = f"{mk.CORE_STATE}/iface/awg0.json"
P1 = (mk.key(1), mk.PSK, "192.0.2.2/32")
HAND = "PostUp = touch /x\n"


def _server(core_system):
    text = mk.conf_text(peers=(P1,), extra_iface=HAND)
    return mk.server(core_system, text=text), text


def _stored(core_system, name: str = "awg0") -> dict:
    return json.loads(core_system.read(f"{mk.CORE_STATE}/iface/{name}.json"))


# ── кто заводит модель ───────────────────────────────────────────────────────
def test_heads_does_not_take_even_an_own_interface_into_a_model(core_system, core_as):
    _k, text = _server(core_system)
    core_as("agent").call("iface.heads")
    assert not core_system.exists(MODEL), "heads завёл модель"
    assert mk.conf(core_system) == text


@pytest.mark.parametrize("op, args", [
    ("iface.params", {}),
    ("iface.addrs", {}),
    ("iface.peer_renew", {"pub": mk.key(9)}),
])
def test_a_first_read_that_names_the_interface_takes_the_model_and_leaves_the_file(core_system, core_as, op, args):
    _k, text = _server(core_system)
    core_as("agent").call(op, iface="awg0", **args)
    assert core_system.exists(MODEL), f"{op} не завёл модель"
    assert mk.conf(core_system) == text, f"{op} переписал файл"


@pytest.mark.parametrize("op, args", [
    ("iface.peer_put", {"peer": mk.peer(2, "192.0.2.3/32")}),
    ("iface.peer_del", {"pub": mk.key(9)}),
    ("iface.rebuild", {"back": (mk.peer(1, "192.0.2.2/32"),)}),
    ("iface.restart", {}),
])
def test_a_first_write_that_names_the_interface_takes_the_model_and_builds_the_file_from_it(core_system, core_as,
                                                                                             op, args):
    _server(core_system)
    core_as("agent").call(op, iface="awg0", **args)
    assert core_system.exists(MODEL), f"{op} не завёл модель"
    text = mk.conf(core_system)
    assert "PostUp" not in text and mk.key(1) in text and mk.values(text, "ListenPort") == ["40000"], text


@pytest.mark.parametrize("op, args", [
    ("iface.conf_peers", {}),
    ("iface.allowed", {}),
    ("iface.conf_wait", {"seen": None, "seconds": 1}),
    ("iface.retire", {}),
])
def test_reads_and_acts_that_do_not_take_a_model(core_system, core_as, op, args):
    _k, text = _server(core_system)
    core_as("agent").call(op, iface="awg0", **args)
    assert not core_system.exists(MODEL), f"{op} завёл модель"
    # гашение уносит конфиг следом `.conf.old` — текст тот же
    got = core_system.read(CONF + ".old").decode() if op == "iface.retire" else mk.conf(core_system)
    assert got == text, f"{op} переписал файл"


def test_heads_follows_a_hand_edit_of_the_interface_section_of_a_model(core_system, core_as):
    """`heads` читает модель, которая уже есть, — с секцией `[Interface]` файла, правленой руками."""
    _server(core_system)
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg0")
    core_system.file(CONF, mk.conf(core_system).replace("40000", "40999"), 0o600)
    [head] = agent.call("iface.heads")
    assert head.port == 40999, head
    assert _stored(core_system)["port"] == 40999, "секция файла не перенесена в модель"


# ── старт по моделям ─────────────────────────────────────────────────────────
def _first_life(core_system, core_env):
    """Служба хоста отработала одну жизнь: модель интерфейса завела операция агента."""
    k, _text = _server(core_system)
    first, agent = mk.start(core_env)
    try:
        agent.call("iface.addrs", iface="awg0")
    finally:
        first.close()
    return k


def test_the_start_rebuilds_an_interface_with_a_model(core_system, core_env):
    _first_life(core_system, core_env)
    core_system.file(CONF, mk.conf(core_system) + "# правка\n", 0o600)
    again, _agent = mk.start(core_env)
    again.close()
    text = mk.conf(core_system)
    assert "PostUp" not in text and "# правка" not in text, text


def test_the_start_does_not_bring_back_a_config_erased_by_hand(core_system, core_env):
    _first_life(core_system, core_env)
    core_system.remove(CONF)
    again, _agent = mk.start(core_env)
    again.close()
    assert not core_system.exists(CONF), "старт воскресил стёртый конфиг"
    assert core_system.exists(MODEL)


def test_the_start_takes_a_model_of_another_form_again_from_the_config(core_system, core_env):
    _first_life(core_system, core_env)
    core_system.file(MODEL, '{"format": 0}', 0o600)
    core_system.file(CONF, mk.conf_text(port=41111, peers=(P1,), extra_iface=HAND), 0o600)
    again, _agent = mk.start(core_env)
    again.close()
    assert _stored(core_system)["port"] == 41111, "модель не по форме не принята заново на старте"
    assert "PostUp" not in mk.conf(core_system), "старт не пересобрал файл из принятой модели"


def test_the_start_passes_quietly_a_model_of_another_form_without_a_config(core_system, core_env, caplog):
    """Модель не по форме и конфиг стёрт: интерфейса нет — старт его пропускает без строки ошибки."""
    _first_life(core_system, core_env)
    core_system.file(MODEL, '{"format": 0}', 0o600)
    core_system.remove(CONF)
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        again, _agent = mk.start(core_env)
        again.close()
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors == [], errors
    assert not core_system.exists(CONF), "старт воскресил стёртый конфиг"


def test_define_takes_the_model_of_the_new_interface(core_system, core_as):
    mk.server(core_system)
    mk.install_server_init(core_system)
    agent = core_as("agent")
    job = agent.call("iface.define", iface="awg1", subnet_prefix="10.8.2", listen_port=41000).job
    for _ in range(DEFINE_S // WAIT_MAX + 2):
        if agent.call("job.wait", id=job, seconds=WAIT_MAX).ran is not None:
            break
    assert _stored(core_system, "awg1")["port"] == 41000, "define не завёл модель"
