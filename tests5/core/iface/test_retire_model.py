"""`iface.retire` снимает модель интерфейса и копию конфига от своей записи (`.bak`), а сам конфиг переименовывает в
`.conf.old`: погашенный интерфейс больше не сервера — перечень конфигов (`iface.heads`) его не называет, по имени он
не выбирается, повтор гашения получает «конфига нет», модель не заводится; конфиг, который заведут под тем же
именем, служба хоста не трогает. Гашение не удалось — модель, копия и конфиг остаются, повтор доберёт.

Цена ошибки: модель, пережившая гашение, — старт службы хоста пересобирает оставшийся конфиг из неё, и
конфиг, который администратор завёл под тем же именем (туннель с хуками), теряет хуки; модель, снятая до
удачного гашения, — поднятый интерфейс остаётся без модели, а повтор его уже не считает своим; конфиг погашенного
под своим именем держит его порт открытым в таблице файервола и даёт выбрать его по имени.
"""
from __future__ import annotations

from tests5.core.iface import _make as mk
from tests5.kit.core import outcome

CONF = f"{mk.AWG_DIR}/awg1.conf"
MODEL = f"{mk.CORE_STATE}/iface/awg1.json"
HAND = "PostUp = touch /x\n"


def _second(core_system, extra: str = ""):
    k = mk.server(core_system)
    core_system.file(CONF, mk.conf_text(addrs=("10.8.2.1/24",), port=42000, extra_iface=extra), 0o600)
    k.up("awg1", addrs=["10.8.2.1/24"], port=42000)
    return k


def test_after_retire_the_model_is_gone(core_system, core_as):
    _second(core_system)
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg1")
    assert core_system.exists(MODEL)
    assert agent.call("iface.retire", iface="awg1") is True
    assert not core_system.exists(MODEL), "модель погашенного интерфейса осталась"
    assert core_system.exists(CONF + ".old")


def test_a_config_with_hooks_under_the_same_name_is_not_rebuilt_by_the_start(core_system, core_env):
    _second(core_system, extra=HAND)
    first, agent = mk.start(core_env)
    try:
        agent.call("iface.addrs", iface="awg1")
        assert agent.call("iface.retire", iface="awg1") is True
    finally:
        first.close()
    hand = mk.conf_text(addrs=("10.8.2.1/24",), port=42000, extra_iface=HAND) + "# своё\n"
    core_system.file(CONF, hand, 0o600)
    again, _agent = mk.start(core_env)
    again.close()
    assert mk.conf(core_system, "awg1") == hand, "старт пересобрал конфиг погашенного интерфейса"
    assert not core_system.exists(MODEL)


def test_a_failed_retire_keeps_the_model(core_system, core_as):
    k = _second(core_system)
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg1")
    k.fail("systemctl-stop")
    k.fail("quick-down")
    outcome.assert_refusal(agent.refused("iface.retire", iface="awg1"), "failed", "down", program="awg-quick")
    assert core_system.exists(MODEL), "модель снята, хотя интерфейс не погашен"
    k.heal()
    assert agent.call("iface.retire", iface="awg1") is True
    assert not core_system.exists(MODEL), "повтор гашения не снял модель"


def test_a_repeated_retire_finds_no_config_and_brings_no_model(core_system, core_as):
    _second(core_system)
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg1")
    assert agent.call("iface.retire", iface="awg1") is True
    outcome.assert_refusal(agent.refused("iface.retire", iface="awg1"), "invalid", "unknown")
    outcome.assert_refusal(agent.refused("iface.addrs", iface="awg1"), "invalid", "unknown")
    assert not core_system.exists(MODEL)


BAK = CONF + ".bak"
OLD = CONF + ".old"


def test_after_retire_the_config_copy_is_gone_and_the_config_is_kept_as_old(core_system, core_as):
    _second(core_system)
    core_system.file(BAK, mk.conf_text(addrs=("10.8.2.1/24",), port=42000), 0o600)
    core_system.file(OLD, "DUMMY прежний след\n", 0o600)
    text = mk.conf(core_system, "awg1")
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg1")
    assert agent.call("iface.retire", iface="awg1") is True
    assert not core_system.exists(BAK), "копия конфига с закрытым ключом пережила гашение"
    assert not core_system.exists(CONF), "конфиг погашенного остался под своим именем"
    assert core_system.read(OLD).decode() == text, "конфиг погашенного не стал следом .conf.old"


def test_a_failed_retire_keeps_the_config_copy(core_system, core_as):
    k = _second(core_system)
    core_system.file(BAK, mk.conf_text(addrs=("10.8.2.1/24",), port=42000), 0o600)
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg1")
    k.fail("systemctl-stop")
    k.fail("quick-down")
    agent.refused("iface.retire", iface="awg1")
    assert core_system.exists(BAK), "копия снята, хотя интерфейс не погашен"
    assert core_system.exists(CONF) and not core_system.exists(OLD), "конфиг переименован, хотя интерфейс не погашен"


def test_the_list_of_configs_after_retire_does_not_bring_the_model_back(core_system, core_as):
    _second(core_system)
    agent = core_as("agent")
    agent.call("iface.addrs", iface="awg1")
    assert agent.call("iface.retire", iface="awg1") is True
    assert "awg0" in {h.name for h in agent.call("iface.heads")}, "стенд: перечень пуст"
    assert "awg1" not in {h.name for h in agent.call("iface.heads")}, "перечень конфигов называет погашенный"
    assert not core_system.exists(MODEL), "перечень конфигов завёл модель погашенного интерфейса заново"
