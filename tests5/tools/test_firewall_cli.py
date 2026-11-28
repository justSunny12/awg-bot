"""`awg-bot firewall …` против договора модуля файервола агента: вызов идёт проводом (кадр, классы клиентов,
акторы, кодек) к подставному исполнителю договора.

Цена ошибки: аварийная команда падает при импорте или зовёт снятую операцию ровно тогда, когда бот недоступен;
подтверждение подтверждает не ту пробу (номер прошлой или ноль) и проверка входа по сроку запирает сервер;
установщик молча не включает фильтр; выключение висит на молчащей службе вместо слов, что проверить.
"""
from __future__ import annotations

import io
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.agent.firewall import api as fw_api
from awgbot.agent.firewall.model import (By, Entries, Filter, HostTable, Off, OsUser, Plan, Resolved, Rivals, Trial,
                                         TrialEnd, TrialId, TrialSeconds)
from awgbot.agent.access.model import rule_of
from awgbot.agent.serve import ACTORS, CLASSES, VIA_CLASSES
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.inproc import InProc
from tools import agentcli
from tools import firewall as cli

pytestmark = pytest.mark.unit

NOW = datetime(2026, 11, 5, 14, 0, tzinfo=timezone.utc)
SOCK = "/nonexistent/awg-agent/agent.sock"


def _at(seconds: int) -> str:
    return (NOW + timedelta(seconds=seconds)).isoformat()


def _trial(tid: int = 7, seconds: int = 180) -> Trial:
    return Trial(tid, "on", ["192.0.2.10"], None, seconds, _at(seconds), By("terminal", "root"))


def _end(outcome: str, tid: int = 7, until: int = 0) -> TrialEnd:
    return TrialEnd(tid, outcome, "on", ["192.0.2.10"], None, ["192.0.2.10"], By("terminal", "root"),  # type: ignore[arg-type]
                    None, _at(until))


class Fw(fw_api.Api):
    """Модуль файервола агента по договору: ответы из своего состояния, журнал вызовов, отказы по операции."""

    def __init__(self) -> None:
        self.on = True
        self.cur: Trial | None = None
        self.done: TrialEnd | None = None
        self.outcome = "confirmed"
        self.roll = "rolled"
        self.tab = HostTable(True, True, True, True, 0, False, ["10.8.1.2"], ["10.8.1.2"], [], [22], ["10.8.1.0/24"],
                             [51820])
        self.res = Resolved(["192.0.2.10/32"], [], [], [], [], False)
        self.fail: dict[str, ApiError] = {}
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def _hit(self, op: str, *args: object) -> None:
        self.calls.append((op, args))
        if op in self.fail:
            raise self.fail[op]

    def ops(self) -> list[str]:
        return [op for op, _ in self.calls]

    def filter(self) -> Filter:
        self._hit("filter")
        return Filter(self.on, ["192.0.2.10"], 22, [], [])

    def trial(self) -> Trial | None:
        self._hit("trial")
        return self.cur

    def last(self) -> TrialEnd | None:
        self._hit("last")
        return self.done

    def resolved(self) -> Resolved:
        self._hit("resolved")
        return self.res

    def table(self) -> HostTable:
        self._hit("table")
        return self.tab

    def rivals(self) -> Rivals:
        self._hit("rivals")
        return Rivals(False, False)

    def preview(self, allow: Entries | None = None, filter: bool | None = None) -> Plan:
        self._hit("preview", allow, filter)
        res = Resolved(list(allow or []), [], [], [], [], not allow)
        return Plan(True, res, 22, ["10.8.1.2"], [22], ["10.8.1.0/24"], [51820], "table inet awg_bot_guard {}")

    def trial_start(self, allow: Entries, seconds: TrialSeconds, user: OsUser = "") -> Trial:
        self._hit("trial_start", allow, seconds, user)
        self.cur = Trial(8, "on", list(allow), None, seconds, _at(seconds), By("terminal", user))
        return self.cur

    def confirm(self, trial: TrialId) -> TrialEnd:
        self._hit("confirm", trial)
        if self.cur is None or self.cur.id != trial:
            raise ApiError("failed", {"why": "trial_gone"})
        self.cur = None
        return _end(self.outcome, trial)

    def rollback(self, trial: TrialId, user: OsUser = "") -> TrialEnd:
        self._hit("rollback", trial, user)
        if self.cur is None or self.cur.id != trial:
            raise ApiError("failed", {"why": "trial_gone"})
        self.cur = None
        return _end(self.roll, trial)

    def disable(self, user: OsUser = "") -> Off:
        self._hit("disable", user)
        ended, self.cur = self.cur, None
        self.on = False
        return Off(None if ended is None else _end("rolled", ended.id), True)


class Gone:
    """Агент не принимает соединение."""
    via = "agent"

    def call(self, method, params=None, **_kw):
        raise RemoteError("unavailable", {"why": "connect"}, via="agent")


def _clients(role: str) -> dict[str, frozenset[str]]:
    """Классы клиентов операций, как их выводит диспетчер агента: из входа правила (`VIA_CLASSES`), пустой вход
    чтения — любой класс; операция вне набора роли или без ролей с провода не открыта никому."""
    out: dict[str, frozenset[str]] = {}
    for name, fn in ops_of(fw_api.Api, "firewall").items():
        r = rule_of(fn)
        if name not in fw_api.SERVED[role] or r is None or not (r.roles or r.anyone):
            out[f"firewall.{name}"] = frozenset()
        elif r.via:
            out[f"firewall.{name}"] = frozenset().union(*(VIA_CLASSES[v] for v in r.via))
        else:
            out[f"firewall.{name}"] = CLASSES
    return out


def _caller(fw: Fw, role: str = "server") -> agentcli.Keyed:
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"cli"}), actor_rules=ACTORS)
    disp.add("firewall", fw_api.Api, fw, clients=_clients(role))
    return agentcli.Keyed(InProc(disp, client="cli", part="cli", via="agent"), SOCK, sleep=lambda _s: None)


class Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def _run(capsys, fw: Fw | None, *argv: str, stdin=None, link=None, role: str = "server"):
    caller = _caller(fw, role) if fw is not None else agentcli.Keyed(Gone(), SOCK)  # type: ignore[arg-type]
    rc = cli.main(list(argv), caller=None if link else caller, link=link, stdin=stdin or io.StringIO(""),
                  now=lambda: NOW, role=lambda: role)
    out = capsys.readouterr()
    return rc, out.out, out.err


@pytest.fixture
def fw() -> Fw:
    return Fw()


# ── сторож импорта и разбор ─────────────────────────────────────────────────

def test_an_unknown_subcommand_is_usage(capsys, fw):
    rc, _out, err = _run(capsys, fw, "allow", "192.0.2.20")
    assert rc == agentcli.RC_USAGE and err and fw.calls == []


def test_without_a_subcommand_it_is_usage(capsys, fw):
    assert _run(capsys, fw)[0] == agentcli.RC_USAGE


# ── confirm ──────────────────────────────────────────────────────────────────

def test_confirm_confirms_the_running_trial_by_its_number(capsys, fw):
    fw.cur = _trial(tid=7)
    rc, out, _err = _run(capsys, fw, "confirm")
    assert rc == agentcli.RC_OK and out
    assert ("confirm", (7,)) in fw.calls, f"подтверждён не номер идущей пробы: {fw.calls}"


@pytest.mark.parametrize("outcome", ["expired", "cut", "rolled"])
def test_confirm_of_a_trial_that_ended_otherwise_is_a_refusal(capsys, fw, outcome):
    fw.cur, fw.outcome = _trial(), outcome
    rc, _out, err = _run(capsys, fw, "confirm")
    assert rc == agentcli.RC_REFUSED and err


def test_confirm_without_a_trial_and_with_the_filter_on_is_ok(capsys, fw):
    rc, out, _err = _run(capsys, fw, "confirm")
    assert rc == agentcli.RC_OK and out and "confirm" not in fw.ops()


def test_confirm_without_a_trial_right_after_an_unconfirmed_one_says_so(capsys, fw):
    fw.done = _end("expired", until=-60)
    rc, _out, err = _run(capsys, fw, "confirm")
    assert rc == agentcli.RC_REFUSED and err


def test_confirm_without_a_trial_long_after_the_last_one_judges_by_the_filter(capsys, fw):
    fw.done, fw.on = _end("expired", until=-(cli.RECENT + 60)), False
    rc, _out, err = _run(capsys, fw, "confirm")
    assert rc == agentcli.RC_REFUSED and err and "filter" in fw.ops()


def test_confirm_racing_the_end_of_the_trial_is_a_refusal(capsys, fw):
    fw.cur = _trial(tid=7)
    fw.fail["confirm"] = ApiError("failed", {"why": "trial_gone", "outcome": "expired"})
    rc, _out, err = _run(capsys, fw, "confirm")
    assert rc == agentcli.RC_REFUSED and err


def test_confirm_not_accepted_by_the_host_service_is_said_in_words(capsys, fw):
    fw.cur = _trial()
    fw.fail["confirm"] = ApiError("failed", {"why": "not_accepted", "op": "fw.host_put", "code": "failed",
                                             "host_why": "exit", "detail": "DUMMY"})
    rc, _out, err = _run(capsys, fw, "confirm")
    assert rc == agentcli.RC_REFUSED and "DUMMY" in err and "not_accepted" not in err


# ── rollback ─────────────────────────────────────────────────────────────────

def test_rollback_rolls_the_running_trial_back_by_its_number(capsys, fw):
    fw.cur = _trial(tid=9)
    rc, out, _err = _run(capsys, fw, "rollback")
    assert rc == agentcli.RC_OK and out
    [(op, args)] = [c for c in fw.calls if c[0] == "rollback"]
    assert args[0] == 9 and args[1], "откат не по номеру идущей пробы или без имени того, кто откатил"


def test_rollback_without_a_trial_does_nothing(capsys, fw):
    rc, out, _err = _run(capsys, fw, "rollback")
    assert rc == agentcli.RC_OK and out and "rollback" not in fw.ops()


# ── off ──────────────────────────────────────────────────────────────────────

def test_off_disables_the_filter_through_the_agent(capsys, fw):
    fw.cur = _trial()
    rc, out, _err = _run(capsys, fw, "off")
    assert rc == agentcli.RC_OK and out and fw.on is False and fw.cur is None


def test_off_when_the_agent_hangs_tries_once_and_says_what_to_check(capsys, fw):
    fw.fail["disable"] = ApiError("timeout")
    rc, _out, err = _run(capsys, fw, "off")
    assert rc == agentcli.RC_REFUSED and err
    assert fw.ops().count("disable") == 1, "выключение повторено на молчащей службе"


# ── status ───────────────────────────────────────────────────────────────────

def test_status_reads_the_filter_the_trial_and_the_table(capsys, fw):
    fw.cur = _trial()
    rc, out, _err = _run(capsys, fw, "status")
    assert rc == agentcli.RC_OK and len(out.splitlines()) >= 6
    assert {"filter", "trial", "table", "rivals"} <= set(fw.ops())


def test_status_when_the_host_service_does_not_answer_the_table_still_prints(capsys, fw):
    fw.fail["table"] = ApiError("unavailable", {"via": "core", "op": "fw.host_state", "code": "unavailable"})
    rc, out, _err = _run(capsys, fw, "status")
    assert rc == agentcli.RC_OK and len(out.splitlines()) >= 6


# ── агента нет ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [["status"], ["confirm"], ["rollback"], ["off"]])
def test_every_subcommand_without_the_agent_is_absent_in_words(capsys, argv):
    rc, _out, err = _run(capsys, None, *argv)
    assert rc == agentcli.RC_ABSENT and err


def test_setup_waits_for_the_agent_no_longer_than_its_term(capsys):
    def connect():
        raise agentcli.Absent(SOCK, missing=True)
    link = cli.Link(connect=connect, wait=0, sleep=lambda _s: None)
    rc, _out, err = _run(capsys, None, "setup", "--allow", "192.0.2.10", "--yes", link=link)
    assert rc == agentcli.RC_ABSENT and err


def test_setup_takes_the_agent_once_it_listens(capsys, fw):
    tries: list[int] = []
    good = _caller(fw)

    def connect():
        tries.append(1)
        if len(tries) < 3:
            raise agentcli.Absent(SOCK, missing=True)
        return good
    link = cli.Link(connect=connect, wait=60, sleep=lambda _s: None)
    rc, _out, _err = _run(capsys, None, "setup", "--allow", "192.0.2.10", "--yes", link=link)
    assert rc == agentcli.RC_OK and len(tries) == 3 and "trial_start" in fw.ops()


# ── setup из установщика ─────────────────────────────────────────────────────

def test_setup_from_the_installer_starts_a_trial_with_its_term(capsys, fw):
    rc, out, _err = _run(capsys, fw, "setup", "--allow", "192.0.2.10, 198.51.100.0/24", "--yes",
                         "--rollback-seconds", "900")
    assert rc == agentcli.RC_OK and out
    [(_op, args)] = [c for c in fw.calls if c[0] == "trial_start"]
    assert args[0] == ["192.0.2.10/32", "198.51.100.0/24"] and args[1] == 900 and args[2]
    assert ("preview", (["192.0.2.10/32", "198.51.100.0/24"], True)) in fw.calls


def test_the_trial_from_setup_is_then_confirmed(capsys, fw):
    assert _run(capsys, fw, "setup", "--allow", "192.0.2.10", "--yes")[0] == agentcli.RC_OK
    assert _run(capsys, fw, "confirm")[0] == agentcli.RC_OK
    assert ("confirm", (8,)) in fw.calls and fw.cur is None


def test_the_trial_from_setup_is_then_rolled_back(capsys, fw):
    assert _run(capsys, fw, "setup", "--allow", "192.0.2.10", "--yes")[0] == agentcli.RC_OK
    assert _run(capsys, fw, "rollback")[0] == agentcli.RC_OK
    assert [c[1][0] for c in fw.calls if c[0] == "rollback"] == [8] and fw.cur is None


def test_setup_without_a_term_takes_the_default_trial_term(capsys, fw):
    _run(capsys, fw, "setup", "--allow", "192.0.2.10", "--yes")
    [(_op, args)] = [c for c in fw.calls if c[0] == "trial_start"]
    assert args[1] == 180


def test_setup_over_a_running_trial_is_a_refusal(capsys, fw):
    fw.fail["trial_start"] = ApiError("failed", {"why": "trial_running"})
    rc, _out, err = _run(capsys, fw, "setup", "--allow", "192.0.2.10", "--yes")
    assert rc == agentcli.RC_REFUSED and err


@pytest.mark.parametrize("argv", [["setup"], ["setup", "--allow", "192.0.2.10", "--rollback-seconds", "5"],
                                  ["setup", "--allow", "192.0.2.10", "--rollback-seconds", "x"]])
def test_setup_arguments_out_of_shape_are_refused_before_the_agent(capsys, fw, argv):
    rc, _out, err = _run(capsys, fw, *argv)
    assert rc == agentcli.RC_USAGE and err and fw.calls == []


def test_setup_with_an_entry_out_of_shape_is_a_usage_error_before_the_agent(capsys, fw):
    rc, _out, err = _run(capsys, fw, "setup", "--allow", "192.0.2.10%eth0", "--yes")
    assert rc == agentcli.RC_USAGE and err and fw.calls == []


def test_setup_without_yes_and_without_a_terminal_is_a_clear_refusal(capsys, fw):
    rc, _out, err = _run(capsys, fw, "setup", "--allow", "192.0.2.10")
    assert rc == agentcli.RC_REFUSED and err and fw.calls == []


def test_setup_without_yes_asks_in_the_terminal(capsys, fw):
    rc, _out, _err = _run(capsys, fw, "setup", "--allow", "192.0.2.10", stdin=Tty("y\n"))
    assert rc == agentcli.RC_OK and "trial_start" in fw.ops()


def test_setup_without_yes_and_a_no_in_the_terminal_leaves_the_filter(capsys, fw):
    rc, _out, err = _run(capsys, fw, "setup", "--allow", "192.0.2.10", stdin=Tty("\n"))
    assert rc == agentcli.RC_REFUSED and err and "trial_start" not in fw.ops()


# ── правила доступа ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("role, ops", [
    ("server", ["filter", "resolved", "rivals", "table", "trial", "last", "preview", "trial_start", "confirm",
                "rollback", "disable"]),
    ("gateway", ["filter", "resolved", "rivals", "disable"]),
])
def test_every_operation_the_command_calls_is_open_to_the_terminal(role, ops):
    clients = _clients(role)
    closed = [op for op in ops if "cli" not in clients[f"firewall.{op}"]]
    assert not closed, f"терминалу роли {role} закрыты: {closed}"


def test_the_gateway_agent_does_not_serve_the_trial(capsys, fw):
    """Подставной агент шлюза честен: путь сервера на нём отказывает — значит, путь шлюза его не зовёт."""
    rc = cli.main(["status"], caller=_caller(fw, "gateway"), role=lambda: "server", now=lambda: NOW)
    capsys.readouterr()
    assert rc == agentcli.RC_REFUSED


# ── шлюз ─────────────────────────────────────────────────────────────────────

def test_status_on_the_gateway_reads_only_what_its_agent_serves(capsys, fw):
    rc, out, err = _run(capsys, fw, "status", role="gateway")
    assert rc == agentcli.RC_OK and out and not err
    assert {"filter", "resolved", "rivals"} <= set(fw.ops()) and not {"trial", "table"} & set(fw.ops())


@pytest.mark.parametrize("argv", [["confirm"], ["rollback"]])
def test_confirm_and_rollback_on_the_gateway_are_a_plain_refusal(capsys, fw, argv):
    rc, _out, err = _run(capsys, fw, *argv, role="gateway")
    assert rc == agentcli.RC_REFUSED and err and fw.calls == []


def test_off_on_the_gateway_disables_the_filter(capsys, fw):
    rc, out, _err = _run(capsys, fw, "off", role="gateway")
    assert rc == agentcli.RC_OK and out and fw.on is False


# ── status: что не так ───────────────────────────────────────────────────────

def _status_out(capsys, fw: Fw) -> str:
    rc, out, _err = _run(capsys, fw, "status")
    assert rc == agentcli.RC_OK
    return out


def test_status_names_the_entries_that_do_not_resolve_apart_from_the_held_ones(capsys, fw):
    fw.res = Resolved([], [], [], ["gone.example.org", "kept.example.org"], ["kept.example.org"], False)
    lines = _status_out(capsys, fw).splitlines()
    gone = [ln for ln in lines if "gone.example.org" in ln]
    kept = [ln for ln in lines if "kept.example.org" in ln]
    assert gone and kept and gone != kept


@pytest.mark.parametrize("fault", ["open_to_all", "no_ports", "file", "admins", "admins_none"])
def test_status_says_what_is_wrong_with_the_list_and_the_table(capsys, fault):
    base = set(_status_out(capsys, Fw()).splitlines())
    fw = Fw()
    if fault == "open_to_all":
        fw.res = replace(fw.res, allow4=[], open_to_all=True)
    elif fault == "no_ports":
        fw.tab = replace(fw.tab, udp_ports=[])
    elif fault == "file":
        fw.tab = replace(fw.tab, in_file=False)
    else:
        fw.tab = replace(fw.tab, admins_live=["10.8.1.9"] if fault == "admins" else None)
    out = _status_out(capsys, fw)
    assert set(out.splitlines()) - base, f"{fault}: состояние не изменилось"
    if fault == "admins":
        assert "10.8.1.9" in out


def test_status_when_the_list_is_not_read_still_prints_the_rest(capsys, fw):
    fw.fail["resolved"] = ApiError("failed", {"why": "DUMMY"})
    rc, out, _err = _run(capsys, fw, "status")
    assert rc == agentcli.RC_OK and len(out.splitlines()) >= 6 and "table" in fw.ops()


# ── confirm: состояние после; rollback подтверждённой ────────────────────────

def test_confirm_then_prints_the_state(capsys, fw):
    fw.cur = _trial()
    assert _run(capsys, fw, "confirm")[0] == agentcli.RC_OK
    after = fw.ops()[fw.ops().index("confirm"):]
    assert {"filter", "resolved", "table"} <= set(after)


def test_confirm_stays_ok_when_the_state_after_it_is_not_read(capsys, fw):
    fw.cur = _trial(tid=7)
    fw.fail["filter"] = ApiError("failed", {"why": "DUMMY"})
    rc, _out, err = _run(capsys, fw, "confirm")
    assert rc == agentcli.RC_OK and err and ("confirm", (7,)) in fw.calls


def test_rollback_that_finds_the_trial_confirmed_is_a_refusal(capsys, fw):
    fw.cur, fw.roll = _trial(), "confirmed"
    rc, _out, err = _run(capsys, fw, "rollback")
    assert rc == agentcli.RC_REFUSED and err


@pytest.mark.parametrize("outcome", ["expired", "cut"])
def test_rollback_that_finds_the_trial_ended_by_itself_is_ok(capsys, fw, outcome):
    fw.cur, fw.roll = _trial(), outcome
    rc, out, _err = _run(capsys, fw, "rollback")
    assert rc == agentcli.RC_OK and out
