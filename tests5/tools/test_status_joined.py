"""`tools/status.py --joined` — одно чтение «администратор есть» для конца перенастройки шлюза: без вывода, исход —
кодом (0 — есть, 1 — нет, 2 — не узнать, 3 — агента нет). И шов «скрипт ↔ инструмент строк агента»: каждая форма
`cli_tool status …` из awg-bot.sh инструментом разбирается.

Цена ошибки: «не узнать» под видом «нет» — человеку с исправным шлюзом велят выпускать команду подключения заново;
вывод у чтения — в конце перенастройки снова строки канала и прочие строки status; форма, которой инструмент не
знает, — перенастройка кончается справкой вместо итога.
"""
from __future__ import annotations

import re

import pytest

from awgbot.agent.identity.model import BindingRef
from awgbot.proto.errors import ApiError
from tests5.kit.shell import flat
from tests5.roles._make import Rig, assemble
from tests5.tools.test_status_cli import SOCK, Gone, _cli
from tools import agentcli
from tools import status as cli

pytestmark = pytest.mark.unit


@pytest.fixture
def gateway(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role="gateway")


def _admin(rig: Rig) -> None:
    rig.assembled.of("identity").api.admin_put([BindingRef(provider="telegram", subject="1", label="", handle="")])


def _joined(capsys, caller) -> tuple[int, str]:
    rc = cli.main([cli.JOINED], caller=caller, role=lambda: pytest.fail("роль не нужна"))
    got = capsys.readouterr()
    return rc, got.out + got.err


class Fail:
    via = "agent"

    def call(self, *_a, **_k):
        pytest.fail("агент позван")


def test_an_admin_is_zero_and_silent(gateway, capsys):
    _admin(gateway)
    assert _joined(capsys, _cli(gateway)) == (cli.RC_ADMIN, "")


def test_no_admin_is_one_and_silent(gateway, capsys):
    assert _joined(capsys, _cli(gateway)) == (cli.RC_NO_ADMIN, "")


def test_a_refused_read_is_unknown_not_no(gateway, monkeypatch, capsys):
    def fail():
        raise ApiError("failed", {"why": "io"})
    monkeypatch.setattr(gateway.assembled.of("identity").api, "admin", fail)
    assert _joined(capsys, _cli(gateway)) == (cli.RC_ADMIN_UNKNOWN, "")


def test_an_absent_agent_is_three_and_silent(capsys):
    link = agentcli.Keyed(Gone(), SOCK, sleep=lambda _s: None)  # type: ignore[arg-type]
    assert _joined(capsys, link) == (agentcli.RC_ABSENT, "")


def test_the_four_outcomes_are_four_codes():
    assert len({cli.RC_ADMIN, cli.RC_NO_ADMIN, cli.RC_ADMIN_UNKNOWN, agentcli.RC_ABSENT}) == 4


# ── шов со скриптом ─────────────────────────────────────────────────────────

def _code(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _script_forms() -> list[tuple[str, ...]]:
    found = re.findall(r"\bcli_tool status((?: [^\s;|&)]+)*)", _code(flat()))
    assert found, "awg-bot.sh не зовёт инструмент строк агента — тест устарел"
    # значение переменной — словом по форме: версия поставки
    return sorted({tuple("5.0.0" if a.startswith('"$') else a for a in f.split()) for f in found})


def test_the_script_calls_the_joined_form():
    assert (cli.JOINED,) in _script_forms()


@pytest.mark.parametrize("form", _script_forms())
def test_every_form_of_the_script_is_taken_by_the_tool(capsys, form):
    link = agentcli.Keyed(Gone(), SOCK, sleep=lambda _s: None)  # type: ignore[arg-type]
    rc = cli.main(list(form), caller=link, role=lambda: "gateway")
    capsys.readouterr()
    assert rc == agentcli.RC_ABSENT, f"форма {form}: код {rc}"


@pytest.mark.parametrize("form", [(cli.JOINED, "x"), ("--tree",), ("--all",)])
def test_a_form_nobody_calls_is_out_of_form_and_the_agent_is_not_asked(capsys, form):
    rc = cli.main(list(form), caller=agentcli.Keyed(Fail(), SOCK), role=lambda: "gateway")  # type: ignore[arg-type]
    capsys.readouterr()
    assert rc == agentcli.RC_USAGE
