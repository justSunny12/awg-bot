"""Подъём клона `take` заданием `zone`, снятие зоны после подъёма, пакеты зоны заданием `apt`,
юнит гостевого экземпляра.

Цена ошибки: подъём зоны при работающем госте — хранилище и юниты гостя переписаны под живым
процессом, его база рвётся посреди записи; закрытый ключ клона в аргументах скрипта — виден
любому `ps` на резерве; снятие зоны поверх идущего подъёма — клон встаёт после снятия и
держит порт основы; второй подъём разом — два клона на одном порту; молчание systemd,
принятое за «гость не работает», — то же, что подъём при работающем госте.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.core.job.model import JOB_ID, WAIT_MAX
from awgbot.core.zone.model import TAKE_S, TOOLS_S

from tests5.core.zone import _make as mk
from tests5.kit.core import outcome
from tests5.kit.core.system import alive, answer


@pytest.fixture()
def zone(core_system):
    mk.raised(core_system)
    return core_system


def _finish(agent, job, kind, ceiling_s):
    for _ in range(ceiling_s // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            assert got.kind == kind and got.id == job, got
            return got.ran
    raise AssertionError(f"задание {job} ({kind}) не кончилось за {ceiling_s} с")


def _take(core_as, cls="agent", **over):
    caller = core_as(cls)
    started = caller.call("zone.take", **mk.take_args(**over))
    assert len(started.job) == JOB_ID, started
    return caller, started.job


# ── take ─────────────────────────────────────────────────────────────────────
def test_take_is_a_zone_job_whose_outcome_is_done(zone, core_as):
    mk.answer(zone, out="take: ok\n")
    agent, job = _take(core_as)
    outcome.assert_ran(_finish(agent, job, "zone", TAKE_S), "ok", how="done")


def test_the_opening_process_raises_the_zone_and_reads_its_job(zone, core_as):
    mk.answer(zone, out="take: ok\n")
    opener, job = _take(core_as, "open")
    outcome.assert_ran(_finish(opener, job, "zone", TAKE_S), "ok", how="done")


def test_the_clone_config_goes_to_the_script_by_input_never_by_arguments(zone, core_as):
    """Конфиг клона собирает служба хоста и отдаёт скрипту вводом."""
    mk.answer(zone, out="take: ok\n")
    agent, job = _take(core_as)
    _finish(agent, job, "zone", TAKE_S)
    [call] = mk.script_calls(zone)
    assert mk.CLONE_PRIV.encode() in call.stdin, "конфиг клона не пришёл скрипту вводом"
    assert mk.PEER_PSK.encode() in call.stdin
    mk.no_secret_in_args(zone)


def test_extra_clone_configs_lie_as_private_files_before_the_run(zone, core_as):
    mk.answer(zone, out="take: ok\n")
    agent, job = _take(core_as, extras=(mk.clone("awg1", mk.EXTRA_PRIV, port=51821),))
    _finish(agent, job, "zone", TAKE_S)
    found = mk.files_with(zone, mk.EXTRA_PRIV)
    assert found, "конфиг клона окна переезда не лёг в хранилище гостя"
    assert all(zone.mode(p) == 0o600 for p in found), [(p, oct(zone.mode(p))) for p in found]
    mk.no_secret_in_args(zone)


TAKE_REFUSALS = ("no_shell", "clone_no_key", "clone_shape", "clone_down", "no_user", "no_python", "guest_put",
                 "guest_hand", "code_dir", "iface_create", "awg_set", "iface_move", "nft_rejected", "mem_write",
                 "state_write")


@pytest.mark.parametrize("why", TAKE_REFUSALS)
def test_a_refused_take_is_the_code_of_its_script(zone, core_as, why):
    mk.answer(zone, err=f"ОШИБКА[{why}]: DUMMY\n", code=1)
    agent, job = _take(core_as)
    outcome.assert_ran(_finish(agent, job, "zone", TAKE_S), "refused", why=why)


def test_a_take_before_the_guest_user_exists_is_no_user_and_lays_no_file(zone, core_as):
    """Пользователя гостя заводит оболочка зоны; его нет — конфиги клонов окна переезда не
    ложатся ничьими, скрипт подъёма не идёт."""
    zone.file("/etc/passwd", "root:x:0:0:root:/root:/bin/bash\n")
    agent, job = _take(core_as, extras=(mk.clone("awg1", mk.EXTRA_PRIV, port=51821),))
    outcome.assert_ran(_finish(agent, job, "zone", TAKE_S), "refused", why="no_user")
    assert mk.script_calls(zone) == [] and mk.files_with(zone, mk.EXTRA_PRIV) == []


@pytest.mark.parametrize("warn", ["netmap_rejected", "netmap_partial", "pool_unparsed", "extra_shape",
                                  "extra_no_conf", "extra_conf_shape", "extra_down", "probe_addr", "dns_down",
                                  "dns_watch", "dns_lists_rejected", "guest_env"])
def test_a_take_warning_reaches_the_agent(zone, core_as, warn):
    mk.answer(zone, out="take: ok\n", err=f"ВНИМАНИЕ[{warn}]: DUMMY\n")
    agent, job = _take(core_as)
    outcome.assert_ran(_finish(agent, job, "zone", TAKE_S), "ok", how="done", warns=(warn,))


@pytest.mark.parametrize("guest", ["active", "activating", "silent", "down"])
def test_take_while_the_guest_works_or_systemd_is_silent_is_busy_and_touches_nothing(zone, core_as, guest):
    mk.units(zone, guest=guest)
    before = zone.tree("/")
    err = core_as("agent").refused("zone.take", **mk.take_args())
    outcome.assert_refusal(err, "busy", "guest")
    assert mk.script_calls(zone) == [] and zone.tree("/") == before
    assert core_as("agent").call("job.running") == (), "отказанный подъём оставил задание"


@pytest.mark.parametrize("guest", ["inactive", "failed"])
def test_take_with_the_guest_stopped_goes(zone, core_as, guest):
    mk.units(zone, guest=guest)
    mk.answer(zone, out="take: ok\n")
    agent, job = _take(core_as)
    outcome.assert_ran(_finish(agent, job, "zone", TAKE_S), "ok", how="done")


def test_a_second_take_while_the_first_runs_is_busy_job(zone, core_as):
    mk.answer(zone, out="take: ok\n", gate="take")
    agent, job = _take(core_as)
    try:
        zone.wait_started(mk.SCRIPT)
        err = core_as("agent").refused("zone.take", **mk.take_args())
        outcome.assert_refusal(err, "busy", "job", kind="zone")
    finally:
        zone.open_gate("take")
    outcome.assert_ran(_finish(agent, job, "zone", TAKE_S), "ok", how="done")
    assert len(mk.script_calls(zone)) == 1


def test_a_hanging_take_is_a_timeout_and_the_script_is_killed(zone, core_faster, core_as):
    mk.answer(zone, hang=True)
    agent, job = _take(core_as)
    outcome.assert_ran(_finish(agent, job, "zone", TAKE_S), "timeout")
    assert not alive(mk.script_calls(zone)[0].pid)


def test_a_take_ceiling_above_the_host_memory_is_cut(zone, core_as):
    from awgbot.core.zone.model import GUEST_HOST_KEEP_MB
    mk.meminfo(zone, 1024)
    mk.answer(zone, out="take: ok\n")
    agent, job = _take(core_as, memory_mb=8192)
    _finish(agent, job, "zone", TAKE_S)
    [call] = mk.script_calls(zone)
    text = " ".join(call.argv) + "\n" + mk.env_text(call)
    assert "8192" not in text and str(1024 - GUEST_HOST_KEEP_MB) in text, text


# ── снятие ждёт подъёма ──────────────────────────────────────────────────────
@pytest.mark.parametrize("op", ["teardown", "wipe"])
def test_teardown_and_wipe_wait_for_a_running_take_then_run(zone, core_as, op):
    """Снятие поверх идущего подъёма ждёт его итога: клон не встаёт после снятия."""
    zone.answers(mk.SCRIPT, answer(out="take: ok\n", gate="take"), answer(out=mk.OK_LINE[op] + "\n"),
                 install=False)
    agent, job = _take(core_as)
    zone.wait_started(mk.SCRIPT)
    box: dict = {}
    t = threading.Thread(target=lambda: box.update(got=core_as("agent").call(f"zone.{op}", nets=mk.NETS)),
                         daemon=True)
    t.start()
    try:
        assert len(mk.script_calls(zone)) == 1, "снятие запустило скрипт, пока подъём ещё идёт"
    finally:
        zone.open_gate("take")
    t.join(60)
    outcome.assert_ran(box["got"], "ok", how="done")
    take_done = [e for e in zone.finished(mk.SCRIPT)]
    calls = mk.script_calls(zone)
    assert len(calls) == 2 and take_done and take_done[0]["pid"] == calls[0].pid, \
        "снятие пошло раньше, чем подъём закончился"
    outcome.assert_ran(_finish(agent, job, "zone", TAKE_S), "ok", how="done")


@pytest.mark.parametrize("op", ["teardown", "wipe"])
def test_teardown_that_did_not_outwait_the_take_is_busy_and_runs_nothing(zone, core_faster, core_as, op):
    mk.answer(zone, out="take: ok\n", gate="take")
    _take(core_as)
    zone.wait_started(mk.SCRIPT)
    try:
        err = core_as("agent").refused(f"zone.{op}", nets=mk.NETS)
        outcome.assert_refusal(err, "busy", "job")
        assert len(mk.script_calls(zone)) == 1
    finally:
        zone.open_gate("take")


def test_the_terminal_tears_the_zone_down_when_the_agent_is_down(zone, core_as):
    mk.answer(zone, out="teardown: ok\n")
    outcome.assert_ran(core_as("cli").call("zone.teardown", nets=mk.NETS), "ok", how="done")


def test_teardown_after_a_failed_take_does_not_wait(zone, core_as):
    zone.answers(mk.SCRIPT, answer(err="ОШИБКА[clone_down]: DUMMY\n", code=1), answer(out="teardown: ok\n"),
                 install=False)
    agent, job = _take(core_as)
    _finish(agent, job, "zone", TAKE_S)
    outcome.assert_ran(core_as("agent").call("zone.teardown", nets=mk.NETS), "ok", how="done")


# ── install_tools ────────────────────────────────────────────────────────────
def test_install_tools_is_an_apt_job(zone, core_as):
    zone.install("apt-get")
    agent = core_as("agent")
    started = agent.call("zone.install_tools", names=("dnsmasq", "conntrack"))
    outcome.assert_ran(_finish(agent, started.job, "apt", TOOLS_S), "ok", how="done")
    installs = [c for c in zone.calls("apt-get") if "install" in c.args]
    assert installs and {"dnsmasq", "conntrack"} <= set(installs[-1].args), installs
    assert "-y" in installs[-1].args or any(a.startswith("--yes") or a == "--assume-yes" for a in installs[-1].args), \
        "пакеты ставятся с вопросом — задание ждёт ответа до срока"


def test_a_failed_install_is_pkg_install(zone, core_as):
    mk.apt(zone, "install", err="E: Unable to locate package\n", code=100)
    agent = core_as("agent")
    started = agent.call("zone.install_tools", names=("dnsmasq",))
    outcome.assert_ran(_finish(agent, started.job, "apt", TOOLS_S), "refused", why="pkg_install")


def test_without_apt_get_install_tools_is_unavailable_apt(zone, core_as):
    zone.uninstall("apt-get")
    outcome.assert_refusal(core_as("agent").refused("zone.install_tools", names=("dnsmasq",)), "unavailable", "apt")
    assert core_as("agent").call("job.running") == ()


def test_a_second_install_while_the_first_runs_is_busy_job(zone, core_as):
    mk.apt(zone, "update", gate="apt")
    agent = core_as("agent")
    started = agent.call("zone.install_tools", names=("dnsmasq",))
    try:
        zone.wait_started("apt-get", 2)
        outcome.assert_refusal(agent.refused("zone.install_tools", names=("conntrack",)), "busy", "job", kind="apt")
    finally:
        zone.open_gate("apt")
    _finish(agent, started.job, "apt", TOOLS_S)


# ── юнит гостя ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("guest, want", [("active", True), ("inactive", False), ("failed", False), ("down", False)])
def test_guest_active_says_whether_the_unit_lives_and_silence_is_not_alive(zone, core_as, guest, want):
    mk.units(zone, guest=guest)
    assert core_as("agent").call("zone.guest_active") is want


def test_guest_active_without_systemctl_is_not_alive(zone, core_as):
    zone.uninstall("systemctl")
    assert core_as("agent").call("zone.guest_active") is False


def test_guest_start_clears_an_old_failure_and_starts(zone, core_as):
    mk.units(zone, verbs={"reset-failed": 1})
    assert core_as("agent").call("zone.guest_start") is None
    verbs = [next((a for a in c.args if not a.startswith("-")), "") for c in zone.calls("systemctl")]
    assert "start" in verbs, verbs
    assert verbs.index("reset-failed") < verbs.index("start"), "юнит, упавший по кругу, systemd не стартует"


@pytest.mark.parametrize("op, verb", [("guest_start", "start"), ("guest_stop", "stop")])
def test_a_guest_unit_that_does_not_obey_is_failed_with_its_verb(zone, core_as, op, verb):
    mk.units(zone, verbs={verb: 1})
    outcome.assert_refusal(core_as("agent").refused(f"zone.{op}"), "failed", verb)
