"""`awg-bot repair` на шлюзе против договора монитора шлюза агента: вызов идёт проводом (кадр, классы клиентов,
акторы, кодек) к подставному исполнителю `gw.mon`.

Цена ошибки: аварийная команда зовёт операцию, которой сборка шлюза не отдаёт, и вместо восстановления обвязки
получает отказ агента — ровно тогда, когда из бота шлюз недоступен; неудача перевыставления выглядит как «Готово».
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.model import rule_of
from awgbot.agent.gw.host.model import Reasserted
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.gw.mon.model import Hardware, Health
from awgbot.agent.serve import ACTORS, CLASSES, VIA_CLASSES
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import ops_of
from awgbot.proto.transport.inproc import InProc
from tools import agentcli
from tools import repair as cli

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"


class Mon:
    """Подставной исполнитель `gw.mon`: `repair` отдаёт заданный исход или отказ."""

    def __init__(self, done: Reasserted | None = None, refuse: ApiError | None = None) -> None:
        self.done, self.refuse = done, refuse
        self.calls: list[str] = []

    def repair(self) -> Reasserted:
        self.calls.append("repair")
        if self.refuse is not None:
            raise self.refuse
        assert self.done is not None
        return self.done

    # прочие операции договора команда не зовёт: вызов — провал теста
    def state(self, live: bool = False) -> Health:
        raise AssertionError("state")

    def hardware(self) -> Hardware:
        raise AssertionError("hardware")

    def refresh(self) -> Health:
        raise AssertionError("refresh")


class Gone:
    """Агент не принимает соединение."""
    via = "agent"

    def call(self, method, params=None, **_kw):
        raise RemoteError("unavailable", {"why": "connect"}, via="agent")


def _clients() -> dict[str, frozenset[str]]:
    """Классы клиентов операций, как их выводит диспетчер агента шлюза (см. `test_firewall_cli._clients`)."""
    out: dict[str, frozenset[str]] = {}
    for name, fn in ops_of(mon_api.Api, "gw.mon").items():
        r = rule_of(fn)
        if name not in mon_api.SERVED["gateway"] or r is None or not (r.roles or r.anyone):
            out[f"gw.mon.{name}"] = frozenset()
        elif r.via:
            out[f"gw.mon.{name}"] = frozenset().union(*(VIA_CLASSES[v] for v in r.via))
        else:
            out[f"gw.mon.{name}"] = CLASSES
    return out


def _caller(mon: Mon) -> agentcli.Keyed:
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"cli"}), actor_rules=ACTORS)
    disp.add("gw.mon", mon_api.Api, mon, clients=_clients())
    return agentcli.Keyed(InProc(disp, client="cli", part="cli", via="agent"), SOCK, sleep=lambda _s: None)


def _run(capsys, mon: Mon | None, *argv: str):
    caller = _caller(mon) if mon is not None else agentcli.Keyed(Gone(), SOCK)  # type: ignore[arg-type]
    rc = cli.main(list(argv), caller=caller)
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_the_command_calls_the_live_operation_of_the_gateway_monitor():
    assert cli.OP == "gw.mon.repair" and "repair" in mon_api.SERVED["gateway"]


def test_done_is_success(capsys):
    mon = Mon(Reasserted(state="done"))
    rc, _out, err = _run(capsys, mon)
    assert rc == agentcli.RC_OK and mon.calls == ["repair"] and not err


@pytest.mark.parametrize(("done", "code"), [(Reasserted(state="failed", why="no_link"), "no_link"),
                                            (Reasserted(state="timeout"), "timeout"),
                                            (Reasserted(state="throttled"), "throttled")])
def test_anything_but_done_is_refused_with_the_code_of_the_cause(capsys, done, code):
    rc, _out, err = _run(capsys, Mon(done))
    assert rc == agentcli.RC_REFUSED and code in err


def test_a_refusal_of_the_agent_is_refused(capsys):
    rc, _out, err = _run(capsys, Mon(refuse=ApiError("busy", {"why": "applying"})))
    assert rc == agentcli.RC_REFUSED and "busy" in err and "gw.mon.repair" in err


def test_without_the_agent_it_is_absent(capsys):
    rc, _out, err = _run(capsys, None)
    assert rc == agentcli.RC_ABSENT and err


def test_an_extra_argument_is_usage_before_the_agent(capsys):
    mon = Mon(Reasserted(state="done"))
    rc, _out, err = _run(capsys, mon, "now")
    assert rc == agentcli.RC_USAGE and err and mon.calls == []
