"""`awg-bot status`: строки частей обёрткой `awg-bot.sh` (подставной `systemctl`) и строки агента `tools/status.py` с
настоящими правилами доступа — собранная роль, диспетчер провода агента, актор терминала `cli:root` классом `cli`.

Цена ошибки: при лежащем агенте команда говорит «всё в порядке» кодом 0, и сторож или человек ищут причину не там;
неактивная часть не названа; до назначения администратора команда падает отказом ролью вместо подсказки, как его
назначить; неответившее чтение выглядит отрицательным фактом («бот не настроен»), и человек меняет исправный токен;
на шлюзе — строки бота сервера вместо связи шлюза с сервером.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from datetime import datetime, timedelta, timezone

from awgbot.agent import serve
from awgbot.agent.gw.join.model import Progress
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto import release
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Moment
from tests5.kit.shell import LIB_DIR, core_globals, core_value, etc_globals, flat, sh_func
from tests5.roles._make import Rig, assemble
from tools import agentcli
from tools import join as join_cli
from tools import status as cli

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"
UNKNOWN = "не узнать"                              # слово правила «не узнать ≠ нет», общее у строк чтений


def _cli(rig: Rig) -> agentcli.Keyed:
    found = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                             log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))
    client = InProc(found, client="cli", part="cli", via=serve.PART)
    client.hello()
    return agentcli.Keyed(client, SOCK, sleep=lambda _s: None)


class Gone:
    via = "agent"

    def call(self, method, params=None, **_kw):
        raise RemoteError("unavailable", {"why": "connect"}, via="agent")


class Closing:
    """Агент останавливается: новых вызовов не берёт."""
    via = "agent"

    def call(self, method, params=None, **_kw):
        raise RemoteError("unavailable", {"why": serve.CLOSING}, via="agent")


NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone(timedelta(hours=3)))
UNTIL = Moment("2026-11-29T13:07:00+03:00")
PAIRING = "подключение командой"                  # метка строки хода подключения на шлюзе
GW_BOT = "бот шлюза"                              # метка строки бота шлюза


def _run(capsys, caller, role: str, *argv: str) -> tuple[int, list[str], str]:
    rc = cli.main(list(argv), caller=caller, role=lambda: role, now=lambda: NOW)
    out = capsys.readouterr()
    return rc, out.out.splitlines(), out.err


@pytest.fixture
def server(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role="server")


@pytest.fixture
def gateway(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role="gateway")


def _labels(lines: list[str]) -> list[str]:
    return [ln.split(":", 1)[0] for ln in lines]


# ── строки агента ───────────────────────────────────────────────────────────

def test_before_the_admin_the_hint_of_the_code_replaces_the_lines_that_need_the_role(server, capsys):
    rc, lines, err = _run(capsys, _cli(server), "server")
    assert rc == agentcli.RC_OK and not err
    assert lines == [agentcli.unclaimed_hint(False)]


def test_before_the_admin_on_a_gateway_the_hint_names_the_connection_from_the_server(gateway, capsys):
    rc, lines, _err = _run(capsys, _cli(gateway), "gateway")
    assert rc == agentcli.RC_OK and lines == [agentcli.unclaimed_hint(True)]
    assert agentcli.unclaimed_hint(True) != agentcli.unclaimed_hint(False)


def test_the_server_shows_its_bot_and_no_version_line_when_versions_agree(server, capsys):
    server.assembled.of("identity").api.admin_ensure()
    rc, lines, err = _run(capsys, _cli(server), "server", "--tree", release.VERSION)
    assert rc == agentcli.RC_OK and not err
    assert _labels(lines) == ["бот"] and UNKNOWN not in lines[0]


def test_a_version_apart_from_the_delivery_is_a_line_with_both(server, capsys):
    server.assembled.of("identity").api.admin_ensure()
    rc, lines, _err = _run(capsys, _cli(server), "server", "--tree", "0.0.1")
    assert rc == agentcli.RC_OK
    ver = [ln for ln in lines if release.VERSION in ln]
    assert len(ver) == 1 and "0.0.1" in ver[0]


def test_an_enabled_bot_is_named(server, capsys, monkeypatch):
    from awgbot.agent.channels.telegram.model import Adapter
    server.assembled.of("identity").api.admin_ensure()
    monkeypatch.setattr(server.assembled.of("channels.telegram").api, "adapter",
                        lambda: Adapter(on=True, number=5, handle="awg_test_bot", name="Test"))
    _rc, lines, _err = _run(capsys, _cli(server), "server")
    assert lines == [ln for ln in lines if "@awg_test_bot" in ln] and len(lines) == 1


def test_a_refused_read_of_the_bot_is_unknown_not_a_negative_fact(server, capsys, monkeypatch):
    server.assembled.of("identity").api.admin_ensure()
    _rc, off, _err = _run(capsys, _cli(server), "server")

    def refused():
        raise ApiError("failed", {"why": "io"})
    monkeypatch.setattr(server.assembled.of("channels.telegram").api, "adapter", refused)
    rc, lines, _err = _run(capsys, _cli(server), "server")
    assert rc == agentcli.RC_OK and len(lines) == 1
    assert UNKNOWN in lines[0] and lines != off, "отказ чтения выдан за «бот не настроен»"


def test_the_gateway_shows_its_channel_and_not_the_bot_of_the_server(gateway, capsys):
    gateway.assembled.of("identity").api.admin_put([BindingRef(provider="telegram", subject="1", label="", handle="")])
    rc, lines, err = _run(capsys, _cli(gateway), "gateway")
    assert rc == agentcli.RC_OK and not err
    assert "бот" not in _labels(lines)
    assert _labels(lines) == ["связь с сервером AWG", "сервер AWG", GW_BOT], lines
    assert all(UNKNOWN not in ln for ln in lines[:2])


def test_a_refused_read_of_the_channel_is_unknown(gateway, capsys, monkeypatch):
    gateway.assembled.of("identity").api.admin_put([BindingRef(provider="telegram", subject="1", label="", handle="")])

    def refused():
        raise ApiError("failed", {"why": "io"})
    monkeypatch.setattr(gateway.assembled.of("gw.channel").api, "state", refused)
    rc, lines, _err = _run(capsys, _cli(gateway), "gateway")
    assert rc == agentcli.RC_OK
    assert UNKNOWN in lines[0] and _labels(lines)[0] == "связь с сервером AWG"


def _gw_bot(rig: Rig, monkeypatch, capsys, adapter) -> tuple[int, str]:
    """Строка бота шлюза при этом ответе адаптера (`adapter` — значение или вызываемое)."""
    rig.assembled.of("identity").api.admin_put([BindingRef(provider="telegram", subject="1", label="", handle="")])
    monkeypatch.setattr(rig.assembled.of("channels.telegram").api, "adapter",
                        adapter if callable(adapter) else lambda: adapter)
    rc, lines, _err = _run(capsys, _cli(rig), "gateway")
    mine = [ln for ln in lines if ln.split(":", 1)[0] == GW_BOT]
    assert len(mine) == 1 and lines[-1] == mine[0], lines
    return rc, mine[0]


def _a(on: bool = True, heard: str | None = None, handle: str = "gw_test_bot", refused: bool = False):
    from awgbot.agent.channels.telegram.model import Adapter
    return Adapter(on=on, number=5 if on else 0, handle=handle if on else "", name="", refused=refused,
                   heard=heard)                                                   # type: ignore[arg-type]


GW_BOT_STATES = {"off": _a(on=False), "refused": _a(heard="refused"), "laid-refused-off": _a(on=False, refused=True),
                 "ok": _a(heard="ok"), "ok-unnamed": _a(heard="ok", handle=""), "unreachable": _a(heard="unreachable"),
                 "unknown": _a(heard=None)}


@pytest.mark.parametrize("state", sorted(GW_BOT_STATES))
def test_the_bot_of_the_gateway_is_a_line_after_the_channel_and_zero(gateway, capsys, monkeypatch, state):
    rc, line = _gw_bot(gateway, monkeypatch, capsys, GW_BOT_STATES[state])
    assert rc == agentcli.RC_OK
    assert ("@gw_test_bot" in line) is (state == "ok")
    assert (UNKNOWN in line) is (state == "unknown"), "«не узнать» и связь с Telegram спутаны"


def test_the_lines_of_the_bot_of_the_gateway_differ_by_state(gateway, capsys, monkeypatch):
    seen = {s: _gw_bot(gateway, monkeypatch, capsys, a)[1] for s, a in GW_BOT_STATES.items()}
    assert seen["laid-refused-off"] == seen["refused"], "отвергнутый токен без прежнего — та же строка отказа"
    assert seen["refused"] != seen["off"], "отвергнутый токен выдан за «не задан»"
    rest = [seen[s] for s in ("off", "refused", "ok", "ok-unnamed", "unreachable", "unknown")]
    assert len(set(rest)) == len(rest), seen


def test_a_refused_read_of_the_bot_of_the_gateway_is_unknown_not_a_state(gateway, capsys, monkeypatch):
    def refused():
        raise ApiError("failed", {"why": "io"})
    rc, line = _gw_bot(gateway, monkeypatch, capsys, refused)
    assert rc == agentcli.RC_OK and UNKNOWN in line
    assert line not in {_gw_bot(gateway, monkeypatch, capsys, a)[1] for a in GW_BOT_STATES.values()}


def test_the_server_has_no_line_of_the_bot_of_a_gateway(server, capsys, monkeypatch):
    server.assembled.of("identity").api.admin_ensure()
    monkeypatch.setattr(server.assembled.of("channels.telegram").api, "adapter", lambda: _a(heard="unreachable"))
    _rc, lines, _err = _run(capsys, _cli(server), "server")
    assert GW_BOT not in _labels(lines) and _labels(lines) == ["бот"]


def _progress(rig: Rig, monkeypatch, got: Progress | None) -> None:
    monkeypatch.setattr(rig.assembled.of("gw.join").api, "progress", lambda: got)


def _p(phase: str, code: str = "", left: int | None = None, **kw) -> Progress:
    return Progress(phase=phase, code=code, tries_left=left, until=UNTIL, id="0123456789abcdef", **kw)  # type: ignore


@pytest.mark.parametrize("got, line", [
    (_p("pairing", "4321", 3), True), (_p("pairing"), True), (_p("accepted"), True), (_p("keyed"), True),
    (_p("keyed", why="plumbing", detail="nft: DUMMY"), True), (_p("linked"), True),
    (_p("done"), False), (_p("refused", why="refused", refused_why="code"), False), (None, False),
], ids=["code", "waiting", "accepted", "keyed", "keyed_plumbing", "linked", "done", "refused", "none"])
def test_the_pairing_line_on_a_gateway_before_the_admin_precedes_the_hint(gateway, capsys, monkeypatch, got, line):
    _progress(gateway, monkeypatch, got)
    rc, lines, _err = _run(capsys, _cli(gateway), "gateway")
    assert rc == agentcli.RC_OK and lines[-1] == agentcli.unclaimed_hint(True)
    assert _labels(lines[:-1]) == ([PAIRING] if line else [])
    assert ("4321" in "\n".join(lines)) == (got is not None and got.code == "4321")
    if got is not None and got.code:
        assert join_cli.until_text(UNTIL, NOW) in lines[0]


def test_the_three_pairing_lines_differ(gateway, capsys, monkeypatch):
    seen = set()
    for got in (_p("pairing", "4321", 3), _p("pairing"), _p("accepted"), _p("keyed"), _p("linked")):
        _progress(gateway, monkeypatch, got)
        seen.add(_run(capsys, _cli(gateway), "gateway")[1][0])
    assert len(seen) == 3, "ожидание кода, ожидание ответа и настройка после кода — разные строки"


def test_a_broken_plumbing_after_the_keys_is_its_own_line_with_the_reason(gateway, capsys, monkeypatch):
    _progress(gateway, monkeypatch, _p("accepted"))
    going = _run(capsys, _cli(gateway), "gateway")[1][0]
    _progress(gateway, monkeypatch, _p("keyed", why="plumbing", detail="nft: DUMMY"))
    broken = _run(capsys, _cli(gateway), "gateway")[1][0]
    assert broken != going and "nft: DUMMY" in broken


def test_with_the_admin_the_pairing_line_comes_first(gateway, capsys, monkeypatch):
    gateway.assembled.of("identity").api.admin_put([BindingRef(provider="telegram", subject="1", label="", handle="")])
    _progress(gateway, monkeypatch, _p("linked"))
    rc, lines, _err = _run(capsys, _cli(gateway), "gateway")
    assert rc == agentcli.RC_OK and _labels(lines) == [PAIRING, "связь с сервером AWG", "сервер AWG", GW_BOT]


def test_a_refused_read_of_the_pairing_is_unknown_not_its_absence(gateway, capsys, monkeypatch):
    def refused():
        raise ApiError("failed", {"why": "io"})
    monkeypatch.setattr(gateway.assembled.of("gw.join").api, "progress", refused)
    rc, lines, _err = _run(capsys, _cli(gateway), "gateway")
    assert rc == agentcli.RC_OK and _labels(lines)[0] == PAIRING and UNKNOWN in lines[0]


def test_the_server_does_not_ask_for_the_pairing(server, capsys, monkeypatch):
    server.assembled.of("identity").api.admin_ensure()
    _rc, lines, _err = _run(capsys, _cli(server), "server")
    assert PAIRING not in _labels(lines)


def test_without_the_agent_it_is_absent(capsys):
    rc, lines, err = _run(capsys, agentcli.Keyed(Gone(), SOCK), "server")  # type: ignore[arg-type]
    assert rc == agentcli.RC_ABSENT and lines == [] and err


def test_a_closing_agent_is_absent(capsys):
    rc, lines, err = _run(capsys, agentcli.Keyed(Closing(), SOCK), "server")  # type: ignore[arg-type]
    assert rc == agentcli.RC_ABSENT and lines == [] and err


def test_an_argument_out_of_form_is_usage(capsys):
    rc, lines, err = _run(capsys, agentcli.Keyed(Gone(), SOCK), "server", "--all")  # type: ignore[arg-type]
    assert rc == agentcli.RC_USAGE and lines == [] and err


# ── обёртка awg-bot.sh ──────────────────────────────────────────────────────

SRC = flat()
UPDATE = (LIB_DIR / "update.sh").read_text(encoding="utf-8")
CORE, AGENT, BOT, TARGET = (core_value(n) for n in ("CORE_SERVICE", "AGENT_SERVICE", "SERVICE", "TARGET_UNIT"))


def _status(tmp_path: Path, *, inactive: tuple[str, ...] = (), tool_rc: int = 0, root: bool = True,
            bot_env: bool = True, disabled: tuple[str, ...] = ()) -> tuple[int, list[str], list[str]]:
    """`cmd_status` с подставными `systemctl` (неактивны — названные юниты, сняты с автозагрузки — `disabled`) и
    инструментом (журнал аргументов, код выхода). Ответ: код, строки stdout, вызовы инструмента."""
    inst = tmp_path / "inst"
    (inst / "awgbot").mkdir(parents=True)
    (inst / "awgbot" / "__version__.py").write_text('__version__ = "5.0.0"\n', encoding="utf-8")
    etc = tmp_path / "etc"
    etc.mkdir()
    log = tmp_path / "tool.log"
    prog = "\n".join([
        "set -euo pipefail", core_globals(tmp_path), etc_globals(tmp_path, etc=etc),
        f'INSTALL_DIR="{inst}"; ETC_DIR="{etc}"; DATA_DIR="{tmp_path}/data"',
        'mkdir -p "$(dirname "$BOT_ENV")"', f'if [[ "{int(bot_env)}" == 1 ]]; then : > "$BOT_ENV"; fi',
        f'off=" {" ".join(inactive)} "; dis=" {" ".join(disabled)} "',
        'systemctl() { if [[ "$1" == is-enabled ]]; then [[ "$dis" != *" ${!#} "* ]]; return; fi; '
        '[[ "$1" == is-active ]] || return 9; if [[ "$off" == *" $2 "* ]]; then echo inactive; return 3; fi; '
        'echo active; }',
        f'am_root() {{ [[ "{int(root)}" == 1 ]]; }}',
        f'cli_tool() {{ echo "$*" >> "{log}"; echo "строка агента"; return {tool_rc}; }}',
        sh_func(SRC, "status_part"), sh_func(UPDATE, "tree_version"), sh_func(SRC, "cmd_status"),
        "rc=0; cmd_status || rc=$?; echo \"rc=$rc\""])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return int(lines[-1].removeprefix("rc=")), lines[:-1], calls


def _of(lines: list[str], unit: str) -> list[str]:
    return [ln for ln in lines if ln.startswith(f"{unit}:")]


def test_all_parts_active_and_the_agent_answering_is_zero(tmp_path):
    rc, lines, calls = _status(tmp_path)
    assert rc == 0
    for unit in (CORE, AGENT, BOT, TARGET):
        assert _of(lines, unit) == [f"{unit}: active"], lines
    assert calls == ["status --tree 5.0.0"], "версия поставки не дошла до строк агента"
    assert "строка агента" in lines


@pytest.mark.parametrize("unit", [CORE, AGENT, BOT])
def test_an_inactive_part_is_one_and_its_line_names_it_and_its_journal(tmp_path, unit):
    rc, lines, _calls = _status(tmp_path, inactive=(unit,))
    assert rc == 1
    line = _of(lines, unit)
    assert len(line) == 1 and f"journalctl -u {unit}" in line[0], lines


def test_an_inactive_target_alone_is_not_a_failed_part(tmp_path):
    """Цель никто не тянет: неактивна она и на здоровом хосте — строка без журнала, как у сбоя, не печатается."""
    rc, lines, _calls = _status(tmp_path, inactive=(TARGET,))
    line = _of(lines, TARGET)
    assert rc == 0 and len(line) == 1 and "inactive" in line[0] and "journalctl" not in line[0], lines


def test_an_agent_that_does_not_answer_is_three_and_the_part_lines_stay(tmp_path):
    rc, lines, _calls = _status(tmp_path, inactive=(AGENT,), tool_rc=agentcli.RC_ABSENT)
    assert rc == 3
    assert all(_of(lines, u) for u in (CORE, AGENT, BOT, TARGET)), lines


def test_a_refusal_of_the_agent_lines_is_not_zero(tmp_path):
    assert _status(tmp_path, tool_rc=agentcli.RC_REFUSED)[0] == 1


def test_without_root_the_agent_is_not_asked_and_the_part_lines_stay(tmp_path):
    rc, lines, calls = _status(tmp_path, root=False)
    assert rc == 0 and calls == []
    assert all(_of(lines, u) for u in (CORE, AGENT, BOT, TARGET)) and "sudo awg-bot status" in lines[-1]


def test_a_bot_without_its_token_is_not_a_failure(tmp_path):
    rc, lines, _calls = _status(tmp_path, inactive=(BOT,), bot_env=False)
    assert rc == 0
    assert len(_of(lines, BOT)) == 1 and "journalctl" not in _of(lines, BOT)[0]


def test_the_delivery_version_is_shown(tmp_path):
    _rc, lines, _calls = _status(tmp_path)
    assert [ln for ln in lines if "5.0.0" in ln]


@pytest.mark.parametrize("bot_env, disabled, rc, journal", [(False, False, 0, False), (True, True, 0, False),
                                                           (True, False, 1, True)],
                         ids=["no-token", "adapter-off", "enabled-down"])
def test_the_bot_line_by_its_file_and_its_autostart(tmp_path, bot_env, disabled, rc, journal):
    """Юнит бота снят с автозагрузки — адаптер Telegram выключен, бот стоит по делу: строка без журнала и без
    сбоя (тот же признак, что у проверки частей после запуска); включён и стоит — сбой части с журналом."""
    got, lines, _calls = _status(tmp_path, inactive=(BOT,), bot_env=bot_env, disabled=(BOT,) if disabled else ())
    assert got == rc
    line = _of(lines, BOT)
    assert len(line) == 1 and ("journalctl" in line[0]) is journal, lines


def test_the_three_bot_lines_differ(tmp_path):
    seen = set()
    for i, (bot_env, disabled) in enumerate([(False, ()), (True, (BOT,)), (True, ())]):
        here = tmp_path / str(i)
        here.mkdir()
        seen.add(_of(_status(here, inactive=(BOT,), bot_env=bot_env, disabled=disabled)[1], BOT)[0])
    assert len(seen) == 3, seen
