"""Процесс открытия резерва временным юнитом: `open_start`, `open_send`, `open_state`, `open_stop`;
сертификат вебхука гостя `webhook_cert`.

Цена ошибки: вход процесса открытия (доли кворума, ключ пакета, токен провайдера DNS) в
аргументах или окружении — виден в `ps` и журнале systemd; файл входа не 0600 — его читает
любой; вход, оставшийся после отказа запуска или остановки, — секреты лежат в памяти хоста без
хозяина; открытие при работающем госте — хранилище монтируется заново под живым процессом;
«не узнать» о юните, принятое за «не работает», — агент запускает второй процесс открытия
поверх первого; сертификат на имя не по форме — строка SAN становится аргументом `openssl`.
"""
from __future__ import annotations

import pytest

from awgbot.core.zone.model import OpenState

from tests5.core.zone import _make as mk
from tests5.kit.core import outcome

SECRET = "DUMMY-open-input-0123456789abcdef"
INPUT = '{"k": "' + SECRET + '", "dns": {"token": "DUMMY-token"}}'
LINE = '{"sealed": "DUMMY-sealed-line-fedcba9876543210"}'


@pytest.fixture()
def opener(core_system):
    mk.raised(core_system)
    mk.store_fresh(core_system)
    core_system.install("systemd-run")
    core_system.program_at("/usr/local/bin/awg-bot", "awg-bot")
    return core_system


def _start(core_as, cls="agent", *, await_k=False):
    return core_as(cls).call("zone.open_start", data=INPUT, await_k=await_k, pkg_bytes=1 << 20, db_bytes=1 << 20,
                             rep_bytes=0)


def _units(system):
    return [c for c in system.calls("systemd-run") if mk.OPEN_UNIT_PREFIX in " ".join(c.args)]


# ── open_start ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cls", ["agent", "cli"])
def test_the_opening_unit_is_set_up_and_the_input_lies_privately_never_in_arguments(opener, core_as, cls):
    assert _start(core_as, cls) is None
    assert len(_units(opener)) == 1, "юнит процесса открытия не поставлен (имя даёт ему класс open)"
    mk.no_secret_in_args(opener, SECRET, "DUMMY-token")
    found = mk.files_with(opener, SECRET)
    assert len(found) == 1 and opener.mode(found[0]) == 0o600, [(p, oct(opener.mode(p))) for p in found]


def test_the_memory_ceiling_of_the_unit_follows_the_sizes(opener, core_as):
    from awgbot.core.zone.model import open_memory_mb
    core_as("agent").call("zone.open_start", data=INPUT, await_k=False, pkg_bytes=900 << 20, db_bytes=300 << 20,
                          rep_bytes=200 << 20)
    [unit] = _units(opener)
    want = open_memory_mb(900 << 20, 300 << 20, 200 << 20)
    assert any(str(want) in a for a in unit.args), f"потолок {want} МБ не в свойствах юнита: {unit.args}"


@pytest.mark.parametrize("guest", ["active", "silent", "down"])
def test_open_start_while_the_guest_works_is_busy_and_touches_nothing(opener, core_as, guest):
    mk.units(opener, guest=guest)
    before = opener.tree("/")
    outcome.assert_refusal(core_as("agent").refused("zone.open_start", data=INPUT, await_k=False, pkg_bytes=0,
                                                    db_bytes=0, rep_bytes=0), "busy", "guest")
    assert _units(opener) == [] and mk.script_calls(opener) == [] and opener.tree("/") == before


def test_a_running_previous_opening_is_stopped_before_the_launch(opener, core_as):
    mk.units(opener, open_={"run": "running"})
    _start(core_as)
    verbs = [(next((a for a in c.args if not a.startswith("-")), ""), " ".join(c.args))
             for c in opener.calls("systemctl")]
    assert any(v == "stop" and mk.OPEN_UNIT_PREFIX in text for v, text in verbs), verbs


@pytest.mark.parametrize("how", ["refused", "absent", "no_installer"])
def test_a_unit_that_was_not_set_is_failed_spawn_and_the_input_is_gone(opener, core_as, how):
    if how == "refused":
        opener.program("systemd-run", err="Failed to start transient service unit\n", code=1)
    elif how == "absent":
        opener.uninstall("systemd-run")
    else:
        opener.remove("/usr/local/bin/awg-bot")
    err = core_as("agent").refused("zone.open_start", data=INPUT, await_k=False, pkg_bytes=0, db_bytes=0, rep_bytes=0)
    outcome.assert_refusal(err, "failed", "spawn")
    assert mk.files_with(opener, SECRET) == [], "вход процесса открытия остался после отказа запуска"


# ── open_send ────────────────────────────────────────────────────────────────
def test_the_second_line_lands_once_privately_for_a_waiting_process(opener, core_as):
    _start(core_as, await_k=True)
    mk.units(opener, open_={"run": "running"})
    assert core_as("agent").call("zone.open_send", line=LINE) is None
    found = mk.files_with(opener, "DUMMY-sealed-line")
    assert len(found) == 1 and opener.mode(found[0]) == 0o600, found
    mk.no_secret_in_args(opener, "DUMMY-sealed-line")
    outcome.assert_refusal(core_as("agent").refused("zone.open_send", line=LINE), "denied", "not_waiting")


def test_the_second_line_is_refused_when_nobody_waits_for_it(opener, core_as):
    _start(core_as, await_k=False)
    mk.units(opener, open_={"run": "running"})
    outcome.assert_refusal(core_as("agent").refused("zone.open_send", line=LINE), "denied", "not_waiting")
    assert mk.files_with(opener, "DUMMY-sealed-line") == []


def test_the_second_line_to_a_process_that_is_gone_is_not_running(opener, core_as):
    _start(core_as, await_k=True)
    mk.units(opener, open_={"run": "exited", "result": "exit-code", "status": 1})
    outcome.assert_refusal(core_as("agent").refused("zone.open_send", line=LINE), "denied", "not_running")


def test_the_second_line_with_systemd_silent_is_failed(opener, core_as):
    _start(core_as, await_k=True)
    mk.units(opener, open_={"run": "down"})
    outcome.assert_refusal(core_as("agent").refused("zone.open_send", line=LINE), "failed")


def test_after_a_stop_the_second_line_is_not_waiting(opener, core_as):
    _start(core_as, await_k=True)
    core_as("agent").call("zone.open_stop")
    mk.units(opener, open_={"run": "running"})
    outcome.assert_refusal(core_as("agent").refused("zone.open_send", line=LINE), "denied", "not_waiting")


# ── open_state ───────────────────────────────────────────────────────────────
def test_no_unit_is_none(opener, core_as):
    got = core_as("cli").call("zone.open_state")
    assert (got.run, got.code) == ("none", None), got


def test_a_running_unit_has_no_code(opener, core_as):
    mk.units(opener, open_={"run": "running"})
    got = core_as("agent").call("zone.open_state")
    assert (got.run, got.code) == ("running", None), got


@pytest.mark.parametrize("result, status, code", [("success", 0, 0), ("exit-code", 3, 3), ("exit-code", 137, 137),
                                                  ("signal", 9, 255), ("oom-kill", 9, 1), ("timeout", 0, 1)])
def test_the_exit_code_is_what_a_piped_run_used_to_give(opener, core_as, result, status, code):
    mk.units(opener, open_={"run": "exited", "result": result, "status": status})
    got = core_as("agent").call("zone.open_state")
    assert isinstance(got, OpenState) and (got.run, got.code, got.result) == ("exited", code, result), got


def test_a_state_systemd_does_not_answer_is_a_refusal_not_a_fact(opener, core_as):
    mk.units(opener, open_={"run": "down"})
    outcome.assert_refusal(core_as("agent").refused("zone.open_state"), "failed")


def test_the_tail_is_short(opener, core_as):
    mk.units(opener, open_={"run": "exited", "result": "exit-code", "status": 1})
    got = core_as("agent").call("zone.open_state")
    assert len(got.tail) <= 200 and "\n" not in got.tail, got


def test_the_opening_process_does_not_see_the_token_of_the_bot_part(opener, core_as):
    """Токен адаптера части бота лежит в настройках службы хоста — песочница процесса открытия
    закрывает и их, как каталог части бота."""
    _start(core_as)
    [unit] = _units(opener)
    hidden = " ".join(a for a in unit.args if a.startswith("InaccessiblePaths="))
    assert "/etc/awg-bot/core" in hidden and "/etc/awg-bot/bot" in hidden, unit.args


def test_the_tail_comes_from_the_stderr_file_in_the_state_of_the_host_service(opener, core_as):
    mk.units(opener, open_={"run": "exited", "result": "exit-code", "status": 1})
    opener.file(mk.OPEN_ERR, "первая\nвторая\nоткрытие: DUMMY отказ\n", 0o600)
    got = core_as("agent").call("zone.open_state")
    assert "DUMMY отказ" in got.tail, got


def test_a_stderr_file_that_is_a_link_gives_no_tail(opener, core_as, tmp_path):
    """Ссылку на месте файла stderr служба хоста не проходит: хвост чужого файла агенту не уходит."""
    mk.units(opener, open_={"run": "exited", "result": "exit-code", "status": 1})
    other = tmp_path / "root-only"
    other.write_text("DUMMY root secret line\n")
    opener.link(mk.OPEN_ERR, str(other))
    got = core_as("agent").call("zone.open_state")
    assert "DUMMY" not in got.tail, got


def test_the_state_of_the_zone_is_a_private_directory_of_the_host_service(opener, core_as):
    """Состояние зоны и stderr процесса открытия — в каталоге службы хоста (0700), а не в
    каталоге, куда пишет кто-то ещё: туда systemd от root дописывает stderr."""
    _start(core_as)
    assert opener.mode(mk.STATE_DIR) == 0o700
    [unit] = _units(opener)
    assert any(opener.logical(a.rsplit(":", 1)[-1]) == mk.OPEN_ERR for a in unit.args), unit.args


# ── open_stop ────────────────────────────────────────────────────────────────
def test_stop_without_a_unit_is_not_a_refusal(opener, core_as):
    assert core_as("cli").call("zone.open_stop") is None


def test_stop_sweeps_the_unread_input(opener, core_as):
    _start(core_as, await_k=True)
    assert mk.files_with(opener, SECRET)
    core_as("agent").call("zone.open_stop")
    assert mk.files_with(opener, SECRET) == [], "непрочитанный вход остался после остановки"


# ── webhook_cert ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("host", ["-rf", "a b", "x;reboot", "a" * 64 + ".example.org", "203.0.113.1\n",
                                  "fe80::1%eth0", "fe80::1%a,DNS:evil.example.org"])
def test_a_host_out_of_shape_is_invalid_before_openssl(opener, core_as, host):
    err = core_as("open").refused("zone.webhook_cert", host=host)
    assert err.name == "invalid", err
    assert opener.calls("openssl") == []


def test_a_failing_openssl_is_failed_spawn_and_leaves_no_key(opener, core_as):
    opener.program("openssl", err="DUMMY openssl error\n", code=1)
    mk.guest_user(opener)
    before = opener.tree(mk.GUEST_STORE)
    outcome.assert_refusal(core_as("agent").refused("zone.webhook_cert", host="203.0.113.1"), "failed", "spawn")
    assert opener.tree(mk.GUEST_STORE) == before, "после отказа openssl в хранилище гостя что-то легло"
