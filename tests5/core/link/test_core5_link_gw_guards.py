"""`link`, сторона шлюза: уборка на старте, юнит обвязки, который не прочитан, таблица аплинка и
имя аплинка.

Цена ошибки: уборка после открытия сокета, снёсшая конфиг идущего вызова, — скрипт получает
путь без файла и отказывает постановке линка; уборка, пропустившая файл прежнего процесса с тем
же номером (после перезагрузки он повторяется), — закрытый ключ остаётся на диске; юнит, который
не прочитан, отданный скрипту пустыми строками, — скрипт идёт с умолчаниями и сверяет конфиг не
с тем, с чем стартует обвязка; тот же отказ в конце транзакции аплинка — замок не отпущен до
предельного срока, откат не возвращает прежний конфиг; тот же отказ в начале транзакции до уборки
давней копии аплинка — агент идёт в откат, и давняя копия встаёт поверх стоящего конфига; итог с
именем линка при начатой транзакции, не отпустивший замок, — прочие прогоны обвязки получают `busy`
до предельного срока; таблица аплинка 254 в юните — маршрут по
умолчанию основной таблицы шлюза уходит в аплинк, шлюз без сети; аплинк с именем линка —
транзакция переписывает конфиг линка.
"""
from __future__ import annotations

import os
import threading

import pytest

from awgbot.core.link.model import GwEnv, UplinkKeys

from tests5.core.link import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.system import AWG_DIR


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    core_system.install("systemctl")
    return core_system


TMP = "/var/lib/awg-core/link"
TEXT = "[Interface]\nAddress = 198.51.100.2/30\n"
UNIT_ENV = {"CLIENT_SUBNET": "192.0.2.0/24", "LINK_IF": "awglink1"}
KEYS = UplinkKeys(pub=mk.PEER_PUB, prev_pub=mk.PUB)


def _holding(scripts, core_as, gate):
    """Чужой прогон обвязки держит её замок, пока тест не откроет ворота `gate`."""
    mk.answer(scripts, mk.GW, out="link: unchanged\n", gate=gate)
    agent = core_as("agent")
    t = threading.Thread(target=lambda: agent.call("link.gw_link_apply", conf=mk.conf(), iface_nets=()))
    t.start()
    scripts.wait_started(mk.GW)
    return t


# ── уборка на старте ─────────────────────────────────────────────────────────
def test_the_start_sweep_takes_a_file_of_a_previous_process_with_the_same_number(scripts, core_as):
    same = f"{TMP}/link-{os.getpid()}-999999.conf"
    other = f"{TMP}/uplink-{os.getpid() + 1}-7.conf"
    scripts.file(same, TEXT, 0o600)
    scripts.file(other, TEXT, 0o600)
    core_as("agent").call("link.gw_state")
    assert not scripts.exists(same), "файл прежнего процесса с тем же номером пережил старт"
    assert not scripts.exists(other), "конфиг прежнего процесса пережил старт"


def test_a_sweep_during_a_call_leaves_the_config_of_that_call(scripts, core_as, core_built):
    mk.answer(scripts, mk.GW, out="link: unchanged\n", gate="sweep")
    agent = core_as("agent")
    agent.call("link.gw_state")                           # старт службы хоста со своей уборкой — до вызова
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("ran", agent.call(
        "link.gw_link_apply", conf=mk.conf(), iface_nets=())))
    t.start()
    try:
        [call] = scripts.wait_started(mk.GW)
        live = next(a for a in call.args if a.startswith(TMP))
        assert scripts.exists(live), call
        core_built.core.settle()                          # шаги после открытия сокета, пока вызов идёт
        assert scripts.exists(live), "уборка сняла конфиг идущего вызова"
    finally:
        scripts.open_gate("sweep")
        t.join(60)
    outcome.assert_ran(box["ran"], "ok", how="unchanged")
    assert not scripts.exists(live), "конфиг вызова остался после него"


def test_a_busy_edit_lock_at_the_end_of_a_revert_is_busy_not_unit_restore(scripts, core_as, monkeypatch):
    """Замок правки юнита занят соседней правкой — итог отвечает `busy` (агент повторит итог и журнал не
    уберёт), а не «прежние ключи не вернулись»."""
    from awgbot.core.link import gw_env
    from awgbot.proto.errors import ApiError
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    agent = core_as("agent")
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    outcome.assert_ran(agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS,
                                  wait=5), "ok", how="installed")

    def busy(self, patch, drop):
        raise ApiError("busy", {"why": "script", "seconds": 5})
    monkeypatch.setattr(gw_env.GwEnvFile, "put", busy)
    mk.answer(scripts, mk.GW, out="uplink: reverted\n")
    err = agent.refused("link.gw_uplink_end", uplink_if="awg0", commit=False, restore=KEYS)
    assert err.name == "busy", err
    monkeypatch.undo()
    mk.answer(scripts, mk.GW, out="uplink: unchanged\n")
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=False, restore=KEYS), "ok",
                       how="unchanged")


# ── юнит обвязки не прочитан ─────────────────────────────────────────────────
def test_link_apply_with_an_unreadable_unit_is_failed_read_and_runs_nothing(scripts, core_as):
    scripts.unreadable(mk.UNIT)
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    err = core_as("agent").refused("link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",))
    outcome.assert_refusal(err, "failed", "read")
    assert scripts.calls(mk.GW) == []


@pytest.mark.parametrize("commit, how", [(True, "committed"), (False, "reverted")])
def test_an_end_after_the_unit_turned_unreadable_runs_and_releases_the_lock(scripts, core_as, core_fast,
                                                                           commit, how):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    agent = core_as("agent")
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    outcome.assert_ran(agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS,
                                  wait=5), "ok", how="installed")
    scripts.unreadable(mk.UNIT)
    mk.answer(scripts, mk.GW, out=f"uplink: {how}\n")
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=commit), "ok", how=how)
    assert len(scripts.calls(mk.GW)) == 2, "итог транзакции не запущен"
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    outcome.assert_ran(agent.call("link.gw_link_apply", conf=mk.conf(), iface_nets=()), "ok", how="unchanged")


@pytest.mark.parametrize("commit", [True, False])
def test_an_end_without_a_begin_does_not_read_the_unit(scripts, core_as, commit):
    scripts.unreadable(mk.UNIT)
    mk.answer(scripts, mk.GW, out="uplink: unchanged\n")
    outcome.assert_ran(core_as("agent").call("link.gw_uplink_end", uplink_if="awg0", commit=commit), "ok",
                       how="unchanged")
    assert len(scripts.calls(mk.GW)) == 1


def test_a_begin_with_an_unreadable_unit_drops_a_stale_copy_and_fails_read_under_the_lock(
        scripts, core_as, core_fast):
    standing, before = f"{AWG_DIR}/awg0.conf", f"{AWG_DIR}/awg0.conf.before"
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.unreadable(mk.UNIT)
    scripts.file(standing, "[Interface]\n# стоящий\n")
    scripts.file(before, "[Interface]\n# давний\n")
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    agent = core_as("agent")
    err = agent.refused("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=5)
    outcome.assert_refusal(err, "failed", "read")
    assert not scripts.exists(before), "давняя копия пережила отказ чтения юнита"
    assert scripts.read(standing) == "[Interface]\n# стоящий\n".encode()
    assert scripts.calls(mk.GW) == []
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    outcome.assert_ran(agent.call("link.gw_link_apply", conf=mk.conf(), iface_nets=()), "ok", how="unchanged")


def test_a_begin_with_an_unreadable_unit_waits_for_the_lock_before_the_read_refusal(
        scripts, core_as, core_dispatcher, core_fast):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    t = _holding(scripts, core_as, "read")
    try:
        scripts.unreadable(mk.UNIT)
        err = CoreCaller(core_dispatcher, "agent").refused("link.gw_uplink_begin", conf=mk.conf("uplink"),
                                                           uplink_if="awg0", keys=KEYS, wait=0)
        assert err.name == "busy", err
    finally:
        scripts.open_gate("read")
        t.join(60)


def test_a_begin_with_the_default_link_name_and_an_unreadable_unit_is_invalid(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.unreadable(mk.UNIT)
    err = core_as("agent").refused("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awglink",
                                   keys=KEYS, wait=5)
    outcome.assert_refusal(err, "invalid", "link")
    assert scripts.calls(mk.GW) == []


def test_link_apply_without_a_unit_still_runs(scripts, core_as):
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    ran = core_as("agent").call("link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",))
    outcome.assert_ran(ran, "ok", how="unchanged")


# ── таблица аплинка ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("table", [253, 254, 255])
def test_gw_env_put_of_a_kernel_uplink_table_is_invalid_before_the_lock_and_leaves_the_unit(
        scripts, core_as, core_dispatcher, core_fast, table):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    before = scripts.read(mk.UNIT)
    t = _holding(scripts, core_as, "table")
    try:
        err = CoreCaller(core_dispatcher, "agent").refused("link.gw_env_put", patch=GwEnv(uplink_table=table))
        outcome.assert_refusal(err, "invalid", "range")
        assert err.data.get("path") == "uplink_table", err
    finally:
        scripts.open_gate("table")
        t.join(60)
    assert scripts.read(mk.UNIT) == before
    assert not any("daemon-reload" in c.args for c in scripts.calls("systemctl"))


@pytest.mark.parametrize("table", [252, 256])
def test_gw_env_put_of_an_uplink_table_next_to_the_kernel_tables_is_written(scripts, core_as, table):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    assert core_as("agent").call("link.gw_env_put", patch=GwEnv(uplink_table=table)).changed is True
    assert core_as("agent").call("link.gw_env").uplink_table == table


@pytest.mark.parametrize("table", [253, 254, 255])
def test_join_finish_with_a_kernel_uplink_table_is_invalid_and_starts_no_job(scripts, core_as, table):
    err = core_as("agent").refused("link.gw_join_finish", channel_port=None, extra=GwEnv(uplink_table=table))
    outcome.assert_refusal(err, "invalid", "range")
    assert err.data.get("path") == "uplink_table", err
    assert scripts.calls(mk.GW) == []


@pytest.mark.parametrize("table", [252, 256])
def test_an_uplink_table_next_to_the_kernel_tables_reaches_the_script(scripts, core_as, table):
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    ran = core_as("agent").call("link.gw_link_apply", conf=mk.conf(), iface_nets=(),
                                extra=GwEnv(uplink_table=table))
    outcome.assert_ran(ran, "ok", how="unchanged")
    [call] = scripts.calls(mk.GW)
    assert str(table) in mk.env_values(call)


# ── аплинк — не линк ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["awglink", "awglink1"], ids=["default", "unit"])
def test_a_begin_with_the_link_name_is_invalid_before_the_lock_and_writes_no_keys(
        scripts, core_as, core_dispatcher, core_fast, name):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    before = scripts.read(mk.UNIT)
    t = _holding(scripts, core_as, "name")
    try:
        err = CoreCaller(core_dispatcher, "agent").refused("link.gw_uplink_begin", conf=mk.conf("uplink"),
                                                           uplink_if=name, keys=KEYS, wait=0)
        outcome.assert_refusal(err, "invalid", "link")
        assert err.data.get("path") == "uplink_if", err
    finally:
        scripts.open_gate("name")
        t.join(60)
    assert scripts.read(mk.UNIT) == before, "ключи признания записаны"
    assert len(scripts.calls(mk.GW)) == 1, "скрипт аплинка запущен"


@pytest.mark.parametrize("commit", [True, False])
def test_an_end_with_the_default_link_name_is_invalid_and_runs_nothing(scripts, core_as, commit):
    mk.answer(scripts, mk.GW, out="uplink: unchanged\n")
    err = core_as("agent").refused("link.gw_uplink_end", uplink_if="awglink", commit=commit)
    outcome.assert_refusal(err, "invalid", "link")
    assert err.data.get("path") == "uplink_if", err
    assert scripts.calls(mk.GW) == []


@pytest.mark.parametrize("commit", [True, False])
def test_an_end_with_the_link_name_after_a_begin_runs_nothing_and_releases_the_lock(scripts, core_as, core_fast,
                                                                                     commit):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    agent = core_as("agent")
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    outcome.assert_ran(agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS,
                                  wait=5), "ok", how="installed")
    err = agent.refused("link.gw_uplink_end", uplink_if="awglink", commit=commit)
    outcome.assert_refusal(err, "invalid", "link")
    assert err.data.get("path") == "uplink_if", err
    assert len(scripts.calls(mk.GW)) == 1, "итог транзакции с именем линка запущен"
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    outcome.assert_ran(agent.call("link.gw_link_apply", conf=mk.conf(), iface_nets=()), "ok", how="unchanged")
