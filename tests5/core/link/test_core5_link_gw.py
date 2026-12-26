"""`link`: сторона шлюза — обвязка (`gw_state`, `gw_env`, `gw_env_put`, `gw_issued`,
`gw_issued_put`), линк (`gw_link_apply`, `gw_link_get`), транзакция аплинка (`gw_uplink_begin`,
`gw_uplink_end`), сопряжение (`gw_join`, `gw_join_finish`), полная обвязка (`gw_reassert`).

Цена ошибки: строка вне белого списка, дошедшая до скрипта, — `PostUp` от root по документу с
сервера; транзакция аплинка, отпустившая замок до итога, — обвязка перезапускается между
началом и концом и ставит аплинк, который вот-вот откатят; конец без начала, отказанный, —
откат после потерянного агента невозможен; «не узнать» юнита, отданное пустым, — агент
переписывает параметры обвязки поверх живых; метка выпуска, переписанная тем же значением, —
лишняя запись файла и ложное «изменено».
"""
from __future__ import annotations

import errno
import os
import threading
from datetime import datetime

import pytest

from awgbot.core.job.model import WAIT_MAX
from awgbot.core.link.model import JOIN_FINISH_S, GwEnv, UplinkKeys
from awgbot.core.os.applylock import ApplyLock
from awgbot.core.os.host import LinuxHost
from awgbot.core.link.gw_env import RELOAD_S

from tests5.core.link import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.client import CoreCaller
from tests5.kit.core.system import CORE_STATE, alive


@pytest.fixture()
def scripts(core_system, core_gateway):
    mk.install(core_system)
    core_system.install("systemctl")
    return core_system


def _no_key_file_left(system):
    for logical, data in system.tree("/").items():
        if logical.startswith(("/opt/awg-bot/install", "/proc")):
            continue
        assert mk.PRIV.encode() not in data, f"файл с ключом линка остался после прогона: {logical}"


# ── gw_env, gw_env_put ───────────────────────────────────────────────────────
UNIT_ENV = {"CLIENT_SUBNET": "192.0.2.0/24", "LINK_IF": "awglink1", "ADMIN_IPS": "192.0.2.10 192.0.2.11",
            "LAN_MODE": "1"}


def test_gw_env_reads_the_unit_lines_as_types(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    got = core_as("agent").call("link.gw_env")
    assert (got.client_subnet, got.link_if, got.admin_ips, got.lan_mode) == \
        ("192.0.2.0/24", "awglink1", ("192.0.2.10", "192.0.2.11"), True), got
    assert got.resolver is None and got.gateway_pubkey is None


def test_gw_env_without_the_unit_is_all_unset(scripts, core_as):
    assert core_as("agent").call("link.gw_env") == GwEnv()


def test_gw_env_of_an_unreadable_unit_is_failed_not_empty(scripts, core_as):
    scripts.unreadable(mk.UNIT)
    assert core_as("agent").refused("link.gw_env").name == "failed"


def test_gw_env_put_writes_the_named_fields_drops_the_listed_and_answers_the_previous(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    got = core_as("agent").call("link.gw_env_put", patch=GwEnv(link_if="awglink2"), drop=("admin_ips", "resolver"))
    assert got.changed is True
    assert (got.prev.link_if, got.prev.admin_ips) == ("awglink1", ("192.0.2.10", "192.0.2.11")), got.prev
    assert got.dropped == ("resolver",), "незаданное до правки поле — в dropped"
    text = scripts.read(mk.UNIT).decode()
    assert "LINK_IF=awglink2" in text and "CLIENT_SUBNET=192.0.2.0/24" in text, text
    # пустая строка на месте, а не снятая: без строки ADMIN_IPS скрипт подставил бы список SSH-доступа
    # снаружи (`${ADMIN_IPS-${SSH_ALLOW:-}}`) как устройства администратора с полным доступом из туннеля
    assert "Environment=ADMIN_IPS=\n" in text and "RESOLVER" not in text, "снятое значение пустеет на месте"
    assert any("daemon-reload" in c.args for c in scripts.calls("systemctl")), "юниты не перечитаны"
    after = core_as("agent").call("link.gw_env")
    assert (after.link_if, after.admin_ips) == ("awglink2", None)


def test_gw_env_put_with_the_same_values_is_unchanged(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    before = scripts.read(mk.UNIT)
    got = core_as("agent").call("link.gw_env_put", patch=GwEnv(link_if="awglink1"))
    assert got.changed is False and scripts.read(mk.UNIT) == before


def test_gw_env_put_whose_reload_fails_puts_the_previous_text_back(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    before = scripts.read(mk.UNIT)
    scripts.program("systemctl", code=1, err="Failed to reload\n", has=["daemon-reload"])
    err = core_as("agent").refused("link.gw_env_put", patch=GwEnv(link_if="awglink2"))
    assert err.name == "failed", err
    assert scripts.read(mk.UNIT) == before


def test_gw_env_put_while_a_setup_run_holds_the_lock_is_busy_script(scripts, core_as, core_dispatcher, core_scaled):
    core_scaled(RELOAD_S)
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    before = scripts.read(mk.UNIT)
    mk.answer(scripts, mk.GW, out="link: unchanged\n", gate="apply")
    agent = core_as("agent")
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("ran", agent.call(
        "link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",))))
    t.start()
    try:
        scripts.wait_started(mk.GW)
        err = CoreCaller(core_dispatcher, "agent").refused("link.gw_env_put", patch=GwEnv(link_if="awglink2"))
        outcome.assert_refusal(err, "busy", "script")
        assert scripts.read(mk.UNIT) == before
    finally:
        scripts.open_gate("apply")
        t.join(60)


# ── gw_issued ────────────────────────────────────────────────────────────────
def test_issued_is_none_until_written_and_then_the_written_moment(scripts, core_as):
    """Момент тот же; смещение в ответе — пояс хоста (время — время хоста)."""
    agent = core_as("agent")
    assert agent.call("link.gw_issued") is None
    assert agent.call("link.gw_issued_put", at="2026-11-19T12:00:00+00:00") is True
    got = agent.call("link.gw_issued")
    assert datetime.fromisoformat(got) == datetime.fromisoformat("2026-11-19T12:00:00+00:00"), got


def test_issued_put_of_the_same_moment_leaves_the_file(scripts, core_as):
    agent = core_as("agent")
    agent.call("link.gw_issued_put", at="2026-11-19T12:00:00+00:00")
    ino = os.stat(scripts.path(mk.ISSUED)).st_ino, scripts.read(mk.ISSUED)
    assert agent.call("link.gw_issued_put", at="2026-11-19T12:00:00+00:00") is False
    assert (os.stat(scripts.path(mk.ISSUED)).st_ino, scripts.read(mk.ISSUED)) == ino


# ── gw_state ─────────────────────────────────────────────────────────────────
def test_gw_state_without_a_summary_is_not_applied(scripts, core_as):
    got = core_as("agent").call("link.gw_state")
    assert (got.installed, got.applied) == (False, False), got


def test_gw_state_reads_the_summary_file(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.file(mk.GW_STATUS, mk.gw_status(GW_STATUS="confirmed", GATEWAY_PUBKEY=mk.PEER_PUB, UPLINK="installed",
                                            UPLINK_IF="awg0", LINK="up", SSH_PORT="2222", ROUTER="192.0.2.254"))
    got = core_as("agent").call("link.gw_state")
    assert (got.installed, got.applied) == (True, True), got
    assert (got.mark, got.gateway_pubkey, got.uplink, got.uplink_if, got.ssh_port, got.router) == \
        ("confirmed", mk.PEER_PUB, "installed", "awg0", 2222, "192.0.2.254"), got


def test_gw_state_of_an_unreadable_summary_is_failed_read(scripts, core_as):
    scripts.unreadable(mk.GW_STATUS)
    outcome.assert_refusal(core_as("agent").refused("link.gw_state"), "failed", "read")


# ── gw_link_get ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ["link", "uplink"])
def test_gw_link_get_without_a_standing_config_is_none(scripts, core_as, kind):
    assert core_as("agent").call("link.gw_link_get", kind=kind) is None


# ── gw_link_apply ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("word", ["unchanged", "syncconf", "restarted"])
def test_link_apply_answers_how_the_script_set_the_link(scripts, core_as, word):
    mk.answer(scripts, mk.GW, out=f"link: {word}\n")
    ran = core_as("agent").call("link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",))
    outcome.assert_ran(ran, "ok", how=word)
    _no_key_file_left(scripts)
    mk.no_secret_in_args(scripts)


@pytest.mark.parametrize("why", ["conf_rejected", "syncconf", "link_down"])
def test_link_apply_refusals_are_its_codes_and_leave_no_key_file(scripts, core_as, why):
    mk.answer(scripts, mk.GW, err=f"ОШИБКА[{why}]: слова\n", code=1)
    ran = core_as("agent").call("link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",))
    outcome.assert_ran(ran, "refused", why=why)
    _no_key_file_left(scripts)


@pytest.mark.parametrize("extra", [[("Interface", 0, "PostUp", "touch /x")], [("Interface", 0, "DNS", "192.0.2.53")],
                                   [("Interface", 0, "Table", "off")]])
def test_a_line_outside_the_allow_list_is_invalid_before_any_file_or_run(scripts, core_as, extra):
    core_as("agent").call("link.gw_state")              # старт службы хоста: её шаги старта — до снимка
    before = scripts.tree("/")
    err = core_as("agent").refused("link.gw_link_apply", conf=mk.conf(extra=extra), iface_nets=())
    assert err.name == "invalid", err
    assert scripts.calls(mk.GW) == [] and scripts.tree("/") == before
    mk.secrets_absent(err.data)


@pytest.mark.parametrize("op", ["link.gw_link_apply", "link.gw_uplink_begin"])
def test_a_temporary_conf_file_not_written_is_failed_write_and_runs_nothing(scripts, core_as, op):
    """Временный файл конфига не лёг (места нет) — по договору «скрипт не запускался», а не внутренний отказ."""
    core_as("agent").call("link.gw_state")              # старт службы хоста: каталог временных файлов уже есть
    scripts.remove(f"{CORE_STATE}/link")
    scripts.file(f"{CORE_STATE}/link", b"DUMMY\n")
    if op == "link.gw_link_apply":
        err = core_as("agent").refused(op, conf=mk.conf(), iface_nets=())
    else:
        scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
        err = core_as("agent").refused(op, conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=0)
    assert (err.name, err.data.get("why")) == ("failed", "write"), err
    assert scripts.calls(mk.GW) == []


@pytest.mark.parametrize("op", ["link.gw_link_apply", "link.gw_uplink_begin"])
def test_a_temporary_conf_file_that_did_not_fit_is_failed_write_and_runs_nothing(scripts, core_as, monkeypatch, op):
    """Каталог на месте, а сам файл конфига не лёг (места нет) — тот же `failed{write}`: голая ошибка ОС ушла бы
    внутренним отказом, для агента исходом неизвестным."""
    real = LinuxHost.write

    def write(self: LinuxHost, path: str, data: bytes, *, mode: int = 0o600) -> None:
        if path.startswith(f"{CORE_STATE}/link/") and path.endswith(".conf"):
            raise OSError(errno.ENOSPC, "No space left on device")
        real(self, path, data, mode=mode)

    monkeypatch.setattr(LinuxHost, "write", write)
    if op == "link.gw_link_apply":
        err = core_as("agent").refused(op, conf=mk.conf(), iface_nets=())
    else:
        scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
        err = core_as("agent").refused(op, conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=0)
    assert (err.name, err.data.get("why")) == ("failed", "write"), err
    assert str(err.data.get("path", "")).startswith(f"{CORE_STATE}/link/"), err.data
    assert scripts.calls(mk.GW) == []


def test_a_conf_of_another_kind_is_invalid_for_the_link(scripts, core_as):
    err = core_as("agent").refused("link.gw_link_apply", conf=mk.conf("uplink"), iface_nets=())
    assert err.name == "invalid", err
    assert scripts.calls(mk.GW) == []


def test_extra_parameters_reach_the_script_over_the_unit(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    mk.answer(scripts, mk.GW, out="link: restarted\n")
    core_as("agent").call("link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",),
                          extra=GwEnv(client_subnet="198.51.100.0/24"))
    [call] = scripts.calls(mk.GW)
    assert "198.51.100.0/24" in mk.env_values(call)


# ── транзакция аплинка ───────────────────────────────────────────────────────
KEYS = UplinkKeys(pub=mk.PEER_PUB, prev_pub=mk.PUB)


def test_begin_writes_the_keys_into_the_unit_installs_and_end_commits(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    mk.answer(scripts, mk.GW, out="uplink: installed\n", has=())
    agent = core_as("agent")
    ran = agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=5)
    outcome.assert_ran(ran, "ok", how="installed")
    assert mk.PEER_PUB in scripts.read(mk.UNIT).decode(), "ключ признания не записан в юнит"
    mk.answer(scripts, mk.GW, out="uplink: committed\n")
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=True), "ok", how="committed")


def test_end_releases_the_lock_in_any_outcome(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    agent = core_as("agent")
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=5)
    mk.answer(scripts, mk.GW, err="ОШИБКА[uplink_down_prev]: слова\n", code=1)
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=False, restore=KEYS), "refused",
                       why="uplink_down_prev")
    mk.answer(scripts, mk.GW, out="link: unchanged\n")
    outcome.assert_ran(agent.call("link.gw_link_apply", conf=mk.conf(), iface_nets=()), "ok", how="unchanged")


def test_the_revert_puts_the_previous_keys_back_into_the_unit(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text({**UNIT_ENV, "GATEWAY_PUBKEY": mk.PUB}))
    agent = core_as("agent")
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0",
               keys=UplinkKeys(pub=mk.PEER_PUB, prev_pub=None), wait=5)
    mk.answer(scripts, mk.GW, out="uplink: reverted\n")
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=False,
                                  restore=UplinkKeys(pub=mk.PUB, prev_pub=None)), "ok", how="reverted")
    text = scripts.read(mk.UNIT).decode()
    assert mk.PUB in text and mk.PEER_PUB not in text, text


def test_an_end_without_a_begin_runs_under_a_brief_lock(scripts, core_as):
    mk.answer(scripts, mk.GW, out="uplink: unchanged\n")
    outcome.assert_ran(core_as("agent").call("link.gw_uplink_end", uplink_if="awg0", commit=False), "ok",
                       how="unchanged")


def test_an_end_while_the_begin_still_runs_is_busy_ours_and_runs_nothing(scripts, core_as, core_dispatcher):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    mk.answer(scripts, mk.GW, out="uplink: installed\n", gate="begin")
    agent = core_as("agent")
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("ran", agent.call(
        "link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=5)))
    t.start()
    try:
        scripts.wait_started(mk.GW)
        err = CoreCaller(core_dispatcher, "agent").refused("link.gw_uplink_end", uplink_if="awg0", commit=True)
        outcome.assert_refusal(err, "busy", "ours")
        assert len(scripts.calls(mk.GW)) == 1
    finally:
        scripts.open_gate("begin")
        t.join(60)


def test_a_begin_while_a_foreign_run_holds_the_lock_is_busy_script_and_leaves_the_unit(scripts, core_as,
                                                                                       core_dispatcher, core_scaled):
    core_scaled(RELOAD_S)
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    before = scripts.read(mk.UNIT)
    mk.answer(scripts, mk.GW, out="link: unchanged\n", gate="apply2")
    agent = core_as("agent")
    t = threading.Thread(target=lambda: agent.call("link.gw_link_apply", conf=mk.conf(), iface_nets=()))
    t.start()
    try:
        scripts.wait_started(mk.GW)
        err = CoreCaller(core_dispatcher, "agent").refused("link.gw_uplink_begin", conf=mk.conf("uplink"),
                                                           uplink_if="awg0", keys=KEYS, wait=0)
        outcome.assert_refusal(err, "busy", "script")
        assert scripts.read(mk.UNIT) == before, "ключи признания записаны без замка"
    finally:
        scripts.open_gate("apply2")
        t.join(60)


@pytest.mark.parametrize("why", ["conf_rejected", "uplink_no_table_off", "uplink_backup", "uplink_write",
                                 "uplink_down_reverted", "uplink_prev_lost"])
def test_begin_refusals_are_their_codes(scripts, core_as, why):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    mk.answer(scripts, mk.GW, err=f"ОШИБКА[{why}]: слова\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0",
                                             keys=KEYS, wait=5), "refused", why=why)


def test_a_begin_with_a_bad_conf_is_invalid_before_the_lock(scripts, core_as):
    err = core_as("agent").refused("link.gw_uplink_begin", conf=mk.conf("uplink", extra=[("Interface", 0, "PostUp",
                                                                                          "x")]),
                                   uplink_if="awg0", keys=KEYS, wait=5)
    assert err.name == "invalid", err
    assert scripts.calls(mk.GW) == []


def test_a_copy_left_by_an_earlier_transaction_is_gone_after_the_next_begin(scripts, core_as):
    """Копия прежнего аплинка, которую итог прежней транзакции не убрал: начало новой убирает её (скрипт
    подставной и файлов не трогает) — иначе отказ проверки конфига и откат агента поставили бы давнюю копию
    поверх стоящего конфига."""
    from tests5.kit.core.system import AWG_DIR
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.file(f"{AWG_DIR}/awg0.conf", "[Interface]\n# стоящий\n")
    scripts.file(f"{AWG_DIR}/awg0.conf.before", "[Interface]\n# давний\n")
    mk.answer(scripts, mk.GW, err="ОШИБКА[conf_rejected]: слова\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0",
                                             keys=KEYS, wait=5), "refused", why="conf_rejected")
    assert not scripts.exists(f"{AWG_DIR}/awg0.conf.before"), "давняя копия пережила начало новой транзакции"
    assert scripts.read(f"{AWG_DIR}/awg0.conf") == "[Interface]\n# стоящий\n".encode()


def test_without_a_standing_uplink_its_only_copy_is_left(scripts, core_as):
    from tests5.kit.core.system import AWG_DIR
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.file(f"{AWG_DIR}/awg0.conf.before", "[Interface]\n# единственная\n")
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    core_as("agent").call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=5)
    assert scripts.exists(f"{AWG_DIR}/awg0.conf.before"), "единственная копия аплинка убрана"


def test_a_first_uplink_mark_left_by_an_earlier_transaction_is_gone_after_the_next_begin(scripts, core_as):
    """Отметка «прежнего не было» (`.first`) от прежней транзакции, которую итог не убрал, при стоящем аплинке:
    начало новой убирает её — иначе отказ проверки конфига и откат агента сняли бы стоящий аплинк целиком (шлюз
    без связи с ботом)."""
    from tests5.kit.core.system import AWG_DIR
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.file(f"{AWG_DIR}/awg0.conf", "[Interface]\n# стоящий\n")
    scripts.file(f"{AWG_DIR}/awg0.conf.first", "")
    mk.answer(scripts, mk.GW, err="ОШИБКА[conf_rejected]: слова\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0",
                                             keys=KEYS, wait=5), "refused", why="conf_rejected")
    assert not scripts.exists(f"{AWG_DIR}/awg0.conf.first"), "давняя отметка пережила начало новой транзакции"
    assert scripts.read(f"{AWG_DIR}/awg0.conf") == "[Interface]\n# стоящий\n".encode()


def test_without_a_standing_uplink_the_first_uplink_mark_is_left(scripts, core_as):
    """Конфига аплинка нет — отметка единственная правда о том, что откату снимать: она остаётся."""
    from tests5.kit.core.system import AWG_DIR
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.file(f"{AWG_DIR}/awg0.conf.first", "")
    mk.answer(scripts, mk.GW, out="uplink: installed\n")
    core_as("agent").call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS, wait=5)
    assert scripts.exists(f"{AWG_DIR}/awg0.conf.first"), "отметка «прежнего не было» убрана без стоящего аплинка"


# ── прогоны скрипта при идущей транзакции аплинка ───────────────────────────
def _begun(scripts, agent):
    """Транзакция аплинка начата: замок обвязки у службы хоста до её итога."""
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    mk.answer(scripts, mk.GW, out="uplink: installed\n", has=["--uplink"])
    mk.answer(scripts, mk.GW, out="uplink: committed\n", has=["--uplink-commit"])
    mk.answer(scripts, mk.GW, out="link: syncconf\n", has=["--link-apply"])
    mk.answer(scripts, mk.GW, out="join: linked\n", has=["--join"])
    mk.answer(scripts, mk.GW, out="готово\n", has=["--apply"])
    outcome.assert_ran(agent.call("link.gw_uplink_begin", conf=mk.conf("uplink"), uplink_if="awg0", keys=KEYS,
                                  wait=5), "ok", how="installed")


def _modes(scripts):
    return [next((a for a in c.args if a.startswith("--")), "") for c in scripts.calls(mk.GW)]


@pytest.mark.parametrize("op, kw", [
    ("link.gw_link_apply", {"conf": mk.conf(), "iface_nets": ()}),
    ("link.gw_join", {"conf": mk.conf(), "channel_port": None}),
], ids=["link_apply", "join"])
def test_a_script_run_during_the_transaction_past_the_lock_wait_is_busy_and_runs_nothing(scripts, core_as,
                                                                                         core_scaled, op, kw):
    core_scaled(RELOAD_S)
    agent = core_as("agent")
    _begun(scripts, agent)
    outcome.assert_refusal(agent.refused(op, **kw), "busy", "script")
    assert _modes(scripts) == ["--uplink"], "прогон пошёл под замком транзакции аплинка"
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=True), "ok", how="committed")


@pytest.mark.parametrize("run", ["link_apply", "join_finish"])
def test_a_script_run_during_the_transaction_waits_for_its_end_and_runs_after_it(scripts, core_as, core_dispatcher,
                                                                                  monkeypatch, run):
    agent = core_as("agent")
    _begun(scripts, agent)
    waiting = threading.Event()
    take = ApplyLock._take

    def spy(self, *args, **kwargs):                   # прогон дошёл до flock: ждёт итога транзакции
        waiting.set()
        return take(self, *args, **kwargs)
    monkeypatch.setattr(ApplyLock, "_take", spy)
    other = CoreCaller(core_dispatcher, "agent")
    box = {}

    def work():
        if run == "link_apply":
            box["ran"] = other.call("link.gw_link_apply", conf=mk.conf(), iface_nets=("192.0.2.0/24",))
        else:
            box["job"] = other.call("link.gw_join_finish", channel_port=None, extra=GwEnv()).job
    t = threading.Thread(target=work)
    t.start()
    try:
        assert waiting.wait(30), "прогон не ждёт замок обвязки — пошёл под замком транзакции"
        assert _modes(scripts) == ["--uplink"], "прогон пошёл до итога транзакции"
        outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=True), "ok", how="committed")
    finally:
        t.join(60)
    if run == "link_apply":
        outcome.assert_ran(box["ran"], "ok", how="syncconf")
    else:
        outcome.assert_ran(_finish(agent, box["job"]), "ok", how="done")
    assert _modes(scripts) == ["--uplink", "--uplink-commit", "--link-apply" if run == "link_apply" else "--apply"]
    assert scripts.calls(mk.GW)[-1].env.get("AWG_GW_LOCK_HELD") == "1", "свой замок прогона скрипту не назван"


def test_the_steps_of_the_transaction_and_a_unit_edit_go_under_its_lock(scripts, core_as):
    agent = core_as("agent")
    _begun(scripts, agent)
    got = agent.call("link.gw_env_put", patch=GwEnv(link_if="awglink2"))
    assert got.changed is True, "правка юнита между шагами транзакции не прошла под её замком"
    outcome.assert_ran(agent.call("link.gw_uplink_end", uplink_if="awg0", commit=True), "ok", how="committed")
    [begin, end] = scripts.calls(mk.GW)
    assert begin.env.get("AWG_GW_LOCK_HELD") == "1" and end.env.get("AWG_GW_LOCK_HELD") == "1"


# ── сопряжение и полная обвязка ──────────────────────────────────────────────
def test_join_is_linked(scripts, core_as):
    mk.answer(scripts, mk.GW, out="join: linked\n")
    outcome.assert_ran(core_as("agent").call("link.gw_join", conf=mk.conf(stamp="7"), channel_port=8443), "ok",
                       how="linked")


@pytest.mark.parametrize("why", ["conf_rejected", "tool_missing", "quarantine_rejected", "link_down"])
def test_join_refusals_are_their_codes(scripts, core_as, why):
    mk.answer(scripts, mk.GW, err=f"ОШИБКА[{why}]: слова\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.gw_join", conf=mk.conf(), channel_port=None), "refused", why=why)


def _finish(agent, job):
    for _ in range(JOIN_FINISH_S // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            assert got.kind == "gwjoin", got
            return got.ran
    raise AssertionError("задание gwjoin не кончилось")


def test_join_finish_is_a_job_and_a_second_one_is_busy(scripts, core_as):
    mk.answer(scripts, mk.GW, out="готово\n", gate="finish")
    agent = core_as("agent")
    job = agent.call("link.gw_join_finish", channel_port=8443, extra=GwEnv(client_subnet="192.0.2.0/24")).job
    scripts.wait_started(mk.GW)
    try:
        err = agent.refused("link.gw_join_finish", channel_port=8443, extra=GwEnv())
        outcome.assert_refusal(err, "busy", "job", kind="gwjoin")
    finally:
        scripts.open_gate("finish")
    outcome.assert_ran(_finish(agent, job), "ok", how="done")


def test_join_finish_refusal_is_the_job_outcome(scripts, core_as):
    mk.answer(scripts, mk.GW, err="ОШИБКА[pkg_install]: dnsmasq не установился\n", code=1)
    agent = core_as("agent")
    job = agent.call("link.gw_join_finish", channel_port=None, extra=GwEnv()).job
    outcome.assert_ran(_finish(agent, job), "refused", why="pkg_install")


def test_reassert_whose_unit_outlives_the_term_is_a_timeout_refusal(scripts, core_as, core_scaled):
    """Юнит ещё работает: откатывать поверх нельзя — отказ `timeout{why: unit}`, а не исход; причина названа, чтобы
    агент отличал срез службой хоста (задание systemd идёт) от срока своего вызова."""
    core_scaled(RELOAD_S)
    scripts.program("systemctl", hang=True, has=["restart"])
    err = core_as("agent").refused("link.gw_reassert")
    outcome.assert_refusal(err, "timeout", "unit", program="systemctl")
    hung = [c for c in scripts.calls("systemctl") if "restart" in c.args]
    assert hung and not any(alive(c.pid) for c in hung)


def test_gw_env_put_whose_reload_fails_names_the_step_the_program_and_its_errors(scripts, core_as):
    scripts.file(mk.UNIT, mk.unit_text(UNIT_ENV))
    scripts.program("systemctl", code=1, out="noise\n", err="Failed to reload daemon\n", has=["daemon-reload"])
    err = core_as("agent").refused("link.gw_env_put", patch=GwEnv(link_if="awglink2"))
    outcome.assert_refusal(err, "failed", "reload", program="systemctl", code=1)
    assert "Failed to reload" in err.data["detail"] and "noise" not in err.data["detail"], err.data
