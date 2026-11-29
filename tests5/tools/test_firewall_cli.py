"""`awg-bot firewall …` против договора модуля файервола агента: вызов идёт проводом (кадр, классы клиентов,
акторы, кодек) к подставному исполнителю договора.

Цена ошибки: аварийная команда падает при импорте или зовёт снятую операцию ровно тогда, когда бот недоступен;
выключение висит на молчащей службе вместо слов, что проверить.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.firewall import api as fw_api
from awgbot.agent.firewall.model import Filter, HostTable, Off, Resolved, Rivals
from awgbot.agent.access.model import rule_of
from awgbot.agent.serve import ACTORS, CLASSES, CLOSING, VIA_CLASSES
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.inproc import InProc
from tools import agentcli
from tools import firewall as cli

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"


class Fw(fw_api.Api):
    """Модуль файервола агента по договору: ответы из своего состояния, журнал вызовов, отказы по операции."""

    def __init__(self) -> None:
        self.on = True
        self.tab = HostTable(True, True, True, True, ["10.8.1.2"], ["10.8.1.2"], [], [22], ["10.8.1.0/24"],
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

    def resolved(self) -> Resolved:
        self._hit("resolved")
        return self.res

    def table(self) -> HostTable:
        self._hit("table")
        return self.tab

    def rivals(self) -> Rivals:
        self._hit("rivals")
        return Rivals(False, False)

    def disable(self) -> Off:
        self._hit("disable")
        self.on = False
        return Off(True)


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


def _run(capsys, fw: Fw | None, *argv: str, role: str = "server"):
    caller = _caller(fw, role) if fw is not None else agentcli.Keyed(Gone(), SOCK)  # type: ignore[arg-type]
    rc = cli.main(list(argv), caller=caller, role=lambda: role)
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


@pytest.mark.parametrize("argv", [["setup", "--allow", "192.0.2.10", "--yes"], ["confirm"], ["rollback"]])
def test_the_login_check_commands_are_gone_and_touch_nothing(capsys, fw, argv):
    """Проверки входа нет: прежние подкоманды — ошибка вызова, агент не зовётся вовсе."""
    rc, _out, err = _run(capsys, fw, *argv)
    assert rc == agentcli.RC_USAGE and err and fw.calls == []


# ── off ──────────────────────────────────────────────────────────────────────

def test_off_disables_the_filter_through_the_agent(capsys, fw):
    rc, out, _err = _run(capsys, fw, "off")
    assert rc == agentcli.RC_OK and out and fw.on is False


def test_off_when_the_agent_hangs_tries_once_and_says_what_to_check(capsys, fw):
    fw.fail["disable"] = ApiError("timeout")
    rc, _out, err = _run(capsys, fw, "off")
    assert rc == agentcli.RC_REFUSED and err
    assert fw.ops().count("disable") == 1, "выключение повторено на молчащей службе"


# ── status ───────────────────────────────────────────────────────────────────

def test_status_reads_the_filter_and_the_table(capsys, fw):
    rc, out, _err = _run(capsys, fw, "status")
    assert rc == agentcli.RC_OK and len(out.splitlines()) >= 6
    assert {"filter", "table", "rivals"} <= set(fw.ops())


def test_status_when_the_host_service_does_not_answer_the_table_still_prints(capsys, fw):
    fw.fail["table"] = ApiError("unavailable", {"via": "core", "op": "fw.host_state", "code": "unavailable"})
    rc, out, _err = _run(capsys, fw, "status")
    assert rc == agentcli.RC_OK and len(out.splitlines()) >= 5


# ── агента нет ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [["status"], ["off"]])
def test_every_subcommand_without_the_agent_is_absent_in_words(capsys, argv):
    rc, _out, err = _run(capsys, None, *argv)
    assert rc == agentcli.RC_ABSENT and err


class Fails:
    """Связь, которая отказывает на одной операции; остальные — к подставному модулю."""
    via = "agent"

    def __init__(self, inner, method: str, *errors: RemoteError) -> None:
        self.inner, self.method, self.errors = inner, method, list(errors)

    def call(self, method, params=None, **kw):
        if method == self.method and self.errors:
            raise self.errors.pop(0)
        return self.inner.call(method, params, **kw)


def _off_via(capsys, fw: Fw, *errors: RemoteError, role: str = "server"):
    caller = agentcli.Keyed(Fails(_caller(fw, role), "firewall.disable", *errors), SOCK,  # type: ignore[arg-type]
                            sleep=lambda _s: None)
    rc = cli.main(["off"], caller=caller, role=lambda: role)
    out = capsys.readouterr()
    return rc, out.out, out.err


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_off_without_the_agent_says_how_to_raise_it_and_where_the_manual_removal_is(capsys, role):
    rc, out, err = _run(capsys, None, "off", role=role)
    assert rc == agentcli.RC_ABSENT and not out and err.strip() == cli._off_absent(agentcli.Absent(SOCK, missing=True))
    _rc, _out, status_err = _run(capsys, None, "status", role=role)
    assert status_err.strip() != err.strip(), "у off — общие слова, без пути снятия"


def test_off_on_a_closing_agent_is_three_with_its_words_and_nothing_disabled(capsys, fw):
    rc, _out, err = _off_via(capsys, fw, RemoteError("unavailable", {"why": CLOSING}, via="agent"))
    assert rc == agentcli.RC_ABSENT and err.strip() == cli._off_absent(agentcli.Absent(SOCK, False, closing=True))
    assert fw.on is True and "disable" not in fw.ops()


def test_off_broken_after_sending_keeps_the_outcome_unknown(capsys, fw):
    rc, _out, err = _off_via(capsys, fw, RemoteError("unavailable", {"why": "io"}, via="agent"),
                             RemoteError("unavailable", {"why": "connect"}, via="agent"))
    assert rc == agentcli.RC_ABSENT
    assert err.strip() == agentcli.absent_text(agentcli.Absent(SOCK, False, sent=True))


def test_the_usage_names_the_codes(capsys, fw):
    rc, _out, err = _run(capsys, fw, "allow")
    assert rc == agentcli.RC_USAGE and len(err.strip().splitlines()) == 2


# ── правила доступа ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("role, ops", [
    ("server", ["filter", "resolved", "rivals", "table", "disable"]),
    ("gateway", ["filter", "resolved", "rivals", "disable"]),
])
def test_every_operation_the_command_calls_is_open_to_the_terminal(role, ops):
    clients = _clients(role)
    closed = [op for op in ops if "cli" not in clients[f"firewall.{op}"]]
    assert not closed, f"терминалу роли {role} закрыты: {closed}"


def test_the_gateway_agent_does_not_serve_the_table(capsys, fw):
    """Подставной агент шлюза честен: путь сервера на нём отказывает — значит, путь шлюза его не зовёт."""
    with pytest.raises(RemoteError):
        cli.Link(_caller(fw, "gateway")).fw().table()
    assert "table" not in fw.ops()


# ── шлюз ─────────────────────────────────────────────────────────────────────

def test_status_on_the_gateway_reads_only_what_its_agent_serves(capsys, fw):
    rc, out, err = _run(capsys, fw, "status", role="gateway")
    assert rc == agentcli.RC_OK and out and not err
    assert {"filter", "resolved", "rivals"} <= set(fw.ops()) and "table" not in fw.ops()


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
