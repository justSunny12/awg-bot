"""Команды терминала поверх агента без живого сокета: разбор аргументов,
повтор под ключом, подтверждение в терминале, журнал действий чтением базы,
ветки awg-bot.sh.

- `call`: значение аргумента — JSON, иначе строка; повтор ключа, пустой ключ,
  операция без модуля — ошибка разбора (код 2), агент не зовётся;
- вызывающая сторона команды: у каждого действия свой ключ, повтор после
  обрыва или срока — под тем же; «занято» — пауза и тот же ключ; отказ
  соединения — «агент не принимает команды», сокета нет — сразу;
- `admin code --add/--replace`: без терминала и с неверным именем хоста агент не
  зовётся вовсе; оба флага разом — ошибка разбора;
- `actions`: фильтры актора и операции (целиком и префиксом, «_» — не шаблон),
  момент, последние N по времени; соединение не пишет; базы нет — не создаётся;
- awg-bot.sh: глаголы требуют root и зовут свой модуль из каталога установки.

Цена ошибки: подтверждение, обойдённое трубой, — смена доступа администратора
сценарием без человека; запись из команды чтения журнала — второй писатель
мимо службы.
"""
from __future__ import annotations

import io
import re
import subprocess
from typing import Any

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.db import Kernel
from awgbot.proto.errors import RemoteError
from tests.botscript import flat
from tools import actions, admin, agentcli, call

pytestmark = pytest.mark.unit

ISSUED = {"code": "ADUMMYCODE01", "expires_at": "2026-11-12T10:10:00+03:00"}


class _Fake:
    """Агент на конце вызывающей стороны: ответы и отказы по очереди, что пришло — в `seen`."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.seen: list[tuple[str, dict, str | None, str | None]] = []

    @property
    def via(self) -> str:
        return "agent"

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        self.seen.append((method, dict(params or {}), actor, idem))
        got = self.answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got, []


def _keyed(fake: _Fake, path: str = "/nonexistent/agent.sock") -> agentcli.Keyed:
    return agentcli.Keyed(fake, path, key="cli-k", sleep=lambda s: None)


def _io(why: str = "io") -> RemoteError:
    return RemoteError("unavailable", {"op": "x", "why": why}, via="agent")


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


# ── call: разбор ────────────────────────────────────────────────────────────

def test_values_are_json_or_else_strings():
    op, params, machine = call.parse(["users.create", "name=Вера", "device_limit=3", 'tags=["a"]',
                                      'code="12"', "on=true", "--json"])
    assert op == "users.create" and machine
    assert params == {"name": "Вера", "device_limit": 3, "tags": ["a"], "code": "12", "on": True}


@pytest.mark.parametrize("argv", [[], ["whoami"], ["access.whoami", "novalue"], ["access.whoami", "=1"],
                                  ["access.whoami", "a=1", "a=2"], ["access whoami"]])
def test_a_malformed_command_is_a_usage_error_and_calls_nothing(argv, capsys):
    fake = _Fake()
    assert call.main(argv, caller=_keyed(fake)) == agentcli.RC_USAGE
    assert fake.seen == [] and capsys.readouterr().err


def test_call_sends_the_terminal_actor_and_a_key(capsys):
    fake = _Fake({"actor": "cli:root"})
    assert call.main(["access.whoami"], caller=_keyed(fake)) == agentcli.RC_OK
    method, params, actor, idem = fake.seen[0]
    assert (method, params, actor) == ("access.whoami", {}, agentcli.ACTOR) and idem


# ── вызывающая сторона: ключи и повторы ─────────────────────────────────────

def test_every_act_of_a_command_has_its_own_key():
    fake = _Fake(1, 2)
    link = _keyed(fake)
    link.call("a.b")
    link.call("a.c")
    keys = [s[3] for s in fake.seen]
    assert len(set(keys)) == 2 and all(k.startswith("cli-k") for k in keys)


@pytest.mark.parametrize("lost", [_io("io"), RemoteError("timeout", {"op": "x"}, via="agent"),
                                  RemoteError("busy", {"retry": True}, via="agent")])
def test_an_unknown_outcome_is_repeated_under_the_same_key(lost):
    fake = _Fake(lost, {"ok": 1})
    assert _keyed(fake).call("identity.admin_code", {"mode": "first"})[0] == {"ok": 1}
    assert len(fake.seen) == 2 and fake.seen[0] == fake.seen[1]


def test_repeats_end_and_the_refusal_comes_out():
    fake = _Fake(*([_io()] * (agentcli.RETRIES + 1)))
    with pytest.raises(RemoteError):
        _keyed(fake).call("a.b")
    assert len(fake.seen) == agentcli.RETRIES + 1 and len({s[3] for s in fake.seen}) == 1


@pytest.mark.parametrize("err", [RemoteError("denied", {"why": "role"}, via="agent"),
                                 RemoteError("failed", {"why": "interrupted"}, via="agent")])
def test_a_refusal_is_not_repeated(err):
    fake = _Fake(err)
    with pytest.raises(RemoteError):
        _keyed(fake).call("a.b")
    assert len(fake.seen) == 1


@pytest.mark.parametrize("why", ["connect", "absent", "unsent"])
def test_a_refused_connection_means_the_agent_is_absent(why, tmp_path):
    there = tmp_path / "agent.sock"
    there.write_text("")
    with pytest.raises(agentcli.Absent) as e:
        _keyed(_Fake(_io(why)), str(there)).call("a.b")
    assert e.value.missing is False


def test_a_lost_answer_then_no_agent_says_the_outcome_is_unknown(tmp_path, capsys):
    there = tmp_path / "agent.sock"
    there.write_text("")
    fresh = _Fake(_io("connect"))
    lost = _Fake(_io("io"), _io("absent"))
    assert call.main(["access.whoami"], caller=_keyed(fresh, str(there))) == agentcli.RC_ABSENT
    plain = capsys.readouterr().err
    assert call.main(["access.whoami"], caller=_keyed(lost, str(there))) == agentcli.RC_ABSENT
    unknown = capsys.readouterr().err
    assert plain and unknown and plain != unknown


def test_no_socket_is_absent_at_once(tmp_path, capsys, monkeypatch):
    path = str(tmp_path / "run" / "agent.sock")
    real = agentcli.connect
    monkeypatch.setattr(agentcli, "connect", lambda: real(path))
    assert call.main(["access.whoami"]) == agentcli.RC_ABSENT
    err = capsys.readouterr().err
    assert path in err and agentcli.SERVICE in err
    assert not (tmp_path / "run").exists()


def test_the_client_knocks_on_the_socket_the_agent_listens_on():
    assert agentcli.connect.__defaults__[0] == serve.SOCK


# ── admin code: подтверждение ───────────────────────────────────────────────

@pytest.mark.parametrize("flag", ["--add", "--replace"])
def test_without_a_terminal_a_flag_is_refused_and_nothing_is_called(flag, capsys):
    fake = _Fake(ISSUED)
    assert admin.main(["code", flag], caller=_keyed(fake), stdin=io.StringIO("srv\n")) == agentcli.RC_REFUSED
    out = capsys.readouterr()
    assert fake.seen == [] and out.out == "" and out.err


@pytest.mark.parametrize("flag", ["--add", "--replace"])
def test_a_wrong_host_name_issues_nothing(flag, capsys, monkeypatch):
    monkeypatch.setattr(agentcli, "hostname", lambda: "srv")
    fake = _Fake(ISSUED)
    for typed in ("srv2\n", "\n", ""):
        assert admin.main(["code", flag], caller=_keyed(fake), stdin=_Tty(typed)) == agentcli.RC_REFUSED
    assert fake.seen == [] and capsys.readouterr().out == ""


@pytest.mark.parametrize("flag, mode", [("--add", "add"), ("--replace", "replace")])
def test_the_typed_host_name_issues_the_code_of_that_mode(flag, mode, capsys, monkeypatch):
    monkeypatch.setattr(agentcli, "hostname", lambda: "srv")
    fake = _Fake(ISSUED)
    assert admin.main(["code", flag], caller=_keyed(fake), stdin=_Tty("srv\n")) == agentcli.RC_OK
    assert [(s[0], s[1]) for s in fake.seen] == [(admin.OP, {"mode": mode})]
    out = capsys.readouterr()
    assert out.out.count(ISSUED["code"]) == 1 and ISSUED["code"] not in out.err


def test_the_first_code_needs_no_terminal(capsys):
    fake = _Fake(ISSUED)
    assert admin.main(["code"], caller=_keyed(fake), stdin=io.StringIO("")) == agentcli.RC_OK
    assert fake.seen[0][1] == {"mode": "first"}


@pytest.mark.parametrize("argv", [[], ["code", "--add", "--replace"], ["code", "--yes"], ["key"]])
def test_admin_usage_errors_call_nothing(argv, capsys):
    fake = _Fake(ISSUED)
    assert admin.main(argv, caller=_keyed(fake), stdin=_Tty("x\n")) == agentcli.RC_USAGE
    assert fake.seen == []


def test_an_interrupted_act_is_told_apart_from_a_plain_refusal(capsys):
    admin.main(["code"], caller=_keyed(_Fake(RemoteError("failed", {"why": "interrupted"}, via="agent"))))
    lost = capsys.readouterr().err
    admin.main(["code"], caller=_keyed(_Fake(RemoteError("failed", {"why": "other"}, via="agent"))))
    plain = capsys.readouterr().err
    assert lost and plain and lost != plain and admin.OP in lost


def test_the_fence_refusal_is_told_apart_from_a_denial_of_rights(capsys):
    """Сервер без кворума — не «терминалу нельзя»: права у терминала есть, действие не выполнено
    из-за кворума, и строка говорит это — у любой команды, что печатает отказ общим способом."""
    fenced = RemoteError("denied", {"why": "fenced"}, via="agent")
    said = agentcli.refusal("devices.remove", fenced)
    plain = agentcli.refusal("devices.remove", RemoteError("denied", {"why": "role"}, via="agent"))
    assert said != plain and "devices.remove" in said and "нельзя" not in said and "кворум" in said
    assert not said.endswith(".") and "\n" not in said
    assert said == agentcli.refusal("devices.remove", fenced, host="шлюза"), "строка зависит от того, чей терминал"
    assert admin.main(["code"], caller=_keyed(_Fake(fenced))) == agentcli.RC_REFUSED
    assert capsys.readouterr().err.strip() == agentcli.refusal(admin.OP, fenced)


# ── actions: журнал чтением базы ────────────────────────────────────────────

def _fill(kernel: Kernel) -> None:
    from datetime import datetime, timedelta, timezone
    t0 = datetime(2026, 11, 6, 14, 0, tzinfo=timezone(timedelta(hours=3)))
    rows = [("telegram:123", "devices.add", "profile:2"), ("cli:root", "identity.admin_code", ""),
            ("cli:root", "identity.adminXcode", ""), ("apikey:k1", "devices.remove", "device:40"),
            ("telegram:1234", "users.create", "")]
    for i, (actor, op, target) in enumerate(rows):
        at = t0 + timedelta(minutes=i)
        ActionLog(kernel, clock=lambda at=at: at).write(actor, op, target=target)


@pytest.fixture
def journal(services) -> str:
    _fill(services.agent.kernel)
    return services.agent.kernel.path


def _shown(journal: str, argv: list[str], capsys) -> list[str]:
    assert actions.main(argv, db=journal) == agentcli.RC_OK
    return capsys.readouterr().out.splitlines()


def test_actions_show_the_last_lines_in_time_order(journal, capsys):
    lines = _shown(journal, ["--limit", "2"], capsys)
    assert [ln.split(" · ")[2] for ln in lines] == ["devices.remove", "users.create"]


@pytest.mark.parametrize("argv, ops", [
    (["--actor", "telegram:123"], ["devices.add"]),
    (["--actor", "telegram"], ["devices.add", "users.create"]),
    (["--op", "identity.admin_code"], ["identity.admin_code"]),
    (["--op", "devices"], ["devices.add", "devices.remove"]),
    (["--op=identity", "--actor=cli:root"], ["identity.admin_code", "identity.adminXcode"]),
])
def test_actions_filters(journal, capsys, argv, ops):
    assert [ln.split(" · ")[2] for ln in _shown(journal, argv, capsys)] == ops


def test_since_is_host_wall_time(journal, capsys):
    from awgbot.util import timeutil
    since = timeutil.fmt_dt_input(timeutil.parse_iso("2026-11-06T14:03:00+03:00"))   # 4-я строка — в поясе показа
    assert [ln.split(" · ")[2] for ln in _shown(journal, ["--since", since], capsys)] == ["devices.remove", "users.create"]


def test_a_line_names_the_actor_target_and_outcome(journal, capsys):
    line = _shown(journal, ["--actor", "apikey:k1"], capsys)[0].split(" · ")
    assert line[1:] == ["apikey:k1", "devices.remove", "device:40", "ok"]


@pytest.mark.parametrize("argv", [["--limit", "0"], ["--limit", "x"], ["--since", "вчера"], ["--who", "a"],
                                  ["--op"]])
def test_actions_usage_errors(journal, capsys, argv):
    assert actions.main(argv, db=journal) == agentcli.RC_USAGE


def test_the_reading_connection_does_not_write(journal):
    kernel = Kernel(journal, on_connect=(actions._read_only,))
    try:
        with pytest.raises(Exception, match="readonly"):
            kernel.conn().execute("DELETE FROM action_log")
    finally:
        kernel.close()
    assert len(actions.rows(journal, actions.parse(["--limit", "100"]))) == 5


def test_no_database_is_not_created(tmp_path, capsys):
    db = tmp_path / "bot.db"
    assert actions.main([], db=str(db)) == agentcli.RC_REFUSED
    assert not db.exists() and capsys.readouterr().err


# ── awg-bot.sh ──────────────────────────────────────────────────────────────

def _func(text: str, name: str) -> str:
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", text, re.S | re.M)
    if m is None:
        m = re.search(rf"^{re.escape(name)}\(\) *\{{[^\n]*\}}$", text, re.M)
    assert m, f"нет функции {name}()"
    return m.group(0)


@pytest.mark.parametrize("verb", ["call", "admin", "apikey", "actions"])
def test_the_verbs_need_root_and_run_their_module_from_the_install_dir(tmp_path, verb):
    inst = tmp_path / "opt"
    (inst / "venv" / "bin").mkdir(parents=True)
    log = tmp_path / "py.log"
    py = inst / "venv" / "bin" / "python"
    py.write_text(f'#!/bin/sh\necho "cwd=$(pwd) argv=$*" >> "{log}"\nexit 4\n', encoding="utf-8")
    py.chmod(0o755)
    src = flat()
    prog = ("set -euo pipefail\n"
            f'INSTALL_DIR="{inst}"; ENV_FILE=e; CONF_DIR=c; DATA_DIR=d\n'
            f'require_root() {{ echo "root-checked" >> "{log}"; }}\n'
            + _func(src, "agent_tool") + "\n" + _func(src, f"cmd_{verb}") + "\n"
            + f'cmd_{verb} sub "two words"\n')
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 4, r.stderr                   # код команды — наружу
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines == ["root-checked", f"cwd={inst} argv=-m tools.{verb} sub two words"], lines
    assert re.search(rf"^\s{{4}}{verb}\)\s+cmd_{verb} \"\$@\" ;;$", src, re.M)
