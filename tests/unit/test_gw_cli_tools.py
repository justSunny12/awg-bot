"""Команды терминала шлюза (`awg-bot ask`, `awg-bot repair`) против подставного
агента шлюза: разбор, список вопросов, ответ на показанный отпечаток,
подтверждение, «уже решено», восстановление; ветки awg-bot.sh.

- `ask`: список — по вопросу на номер, у каждого обе команды ответа и то, что
  отличается (отпечаток, аккаунты Telegram, части почты, группы настроек);
  пустой — своей строкой; агент зовётся одним чтением;
- `ask accept|keep <раздел>`: ответ — на отпечаток вопроса, который команда
  только что показала; `accept` — только из терминала и только набранным именем
  шлюза, иначе агент не зовётся (без терминала — вовсе); `keep` подтверждения не
  просит; «уже решено» — своим кодом возврата, и вопрос, которого нет в
  списке, — тоже, без ответа агенту; «занято» и «не вышло» — отказ;
- `repair`: итог словами, неудача — кодом 1 с причиной;
- отказ агента называет терминал шлюза, отказ на сервере — по-прежнему
  терминал сервера;
- awg-bot.sh: `ask` и `repair` требуют root, на сервере отказывают, не запуская
  инструмента; на шлюзе зовут свой модуль из каталога установки.

Цена ошибки: согласие, обойдённое трубой, — сценарий без человека принимает
присланное сервером (в том числе новых администраторов шлюза); ответ не на тот
отпечаток — согласие на одно значение становится согласием на другое;
«уже решено» с кодом успеха — сценарий считает, что его ответ применён.
"""
from __future__ import annotations

import io
import re
import subprocess
from typing import Any

import pytest

from awgbot.agent.gw.model import Answer, Binding, Health, Question, Repaired
from awgbot.proto import codec
from awgbot.proto.errors import RemoteError
from tests.botscript import flat
from tools import agentcli, ask, repair

pytestmark = pytest.mark.unit

HOST = "gw-test"
P_ADMIN = "a1" * 32
P_UPLINK = "b2" * 32
P_LINK = "c3" * 32

ADMIN_Q = Question(section="admin", server_print=P_ADMIN, adds=(Binding("777000111", "name"),),
                   drops=(Binding("123456789", ""),))
UPLINK_Q = Question(section="uplink", server_print=P_UPLINK, key_print="ab12cd34ef56ab12", device="DUMMYkey")
LINK_Q = Question(section="link", server_print=P_LINK, key_print=P_LINK[:16], carries=True)
MAIL_Q = Question(section="mail", server_print="d4" * 32, mail=("box", "servers"))
KEEP_Q = Question(section="keep_same", server_print="e5" * 32, keep_at="2026-11-10T12:00:00+03:00",
                  keep_groups=("DUMMY-group-a", "DUMMY-group-b"))


def _qs(*qs: Question) -> Any:
    return codec.encode(list[Question], list(qs))


def _ans(state: str, section: str = "admin", accepted: bool = True, why: str = "") -> Any:
    return codec.encode(Answer, Answer(state=state, section=section, accepted=accepted, why=why))  # type: ignore[arg-type]


class _Fake:
    """Агент шлюза на конце вызывающей стороны: ответы по очереди, что пришло — в `seen`."""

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

    @property
    def ops(self) -> list[str]:
        return [s[0] for s in self.seen]


def _keyed(fake: _Fake) -> agentcli.Keyed:
    return agentcli.Keyed(fake, "/nonexistent/agent.sock", key="cli-k", sleep=lambda s: None)


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def _host(monkeypatch):
    monkeypatch.setattr(agentcli, "hostname", lambda: HOST)


# ── список ──────────────────────────────────────────────────────────────────

def test_no_questions_is_its_own_line_and_one_read(capsys):
    fake = _Fake(_qs())
    assert ask.main([], caller=_keyed(fake)) == agentcli.RC_OK
    assert capsys.readouterr().out.strip() == ask.listing([])
    assert fake.seen == [("gw.questions", {}, agentcli.ACTOR, "cli-k.1")]


def test_every_question_gets_a_number_the_difference_and_both_answers(capsys):
    fake = _Fake(_qs(LINK_Q, UPLINK_Q, ADMIN_Q, MAIL_Q, KEEP_Q))
    assert ask.main([], caller=_keyed(fake)) == agentcli.RC_OK
    out = capsys.readouterr().out
    blocks = out.strip().split("\n\n")
    assert [b.split(".", 1)[0] for b in blocks] == ["1", "2", "3", "4", "5"]
    for block, q in zip(blocks, (LINK_Q, UPLINK_Q, ADMIN_Q, MAIL_Q, KEEP_Q)):
        assert f"sudo awg-bot ask accept {q.section}" in block and f"sudo awg-bot ask keep {q.section}" in block
        assert all(line in block for line in ask.describe(q))
    assert UPLINK_Q.key_print in blocks[1] and UPLINK_Q.device in blocks[1] and LINK_Q.key_print in blocks[0]
    assert "777000111" in blocks[2] and "@name" in blocks[2] and "123456789" in blocks[2]
    assert "DUMMY-group-a" in blocks[4] and "DUMMY-group-b" in blocks[4]
    assert P_ADMIN not in out, "полный отпечаток — служебный: человеку показывают короткий"


def test_the_admin_question_tells_adds_from_drops():
    adds_only = ask.describe(Question(section="admin", server_print=P_ADMIN, adds=(Binding("222", ""),)))
    drops_only = ask.describe(Question(section="admin", server_print=P_ADMIN, drops=(Binding("222", ""),)))
    assert adds_only != drops_only
    assert sum("222" in ln for ln in adds_only) == 1 and sum("222" in ln for ln in drops_only) == 1


def test_the_link_question_says_whether_the_link_carries_traffic():
    quiet = Question(section="link", server_print=P_LINK, key_print=P_LINK[:16], carries=False)
    assert ask.describe(LINK_Q) != ask.describe(quiet)


# ── ответ ───────────────────────────────────────────────────────────────────

def test_accept_answers_the_print_it_has_just_shown(capsys):
    fake = _Fake(_qs(UPLINK_Q, ADMIN_Q), _ans("ok"))
    assert ask.main(["accept", "admin"], caller=_keyed(fake), stdin=_Tty(f"{HOST}\n")) == agentcli.RC_OK
    assert fake.ops == ["gw.questions", "gw.answer"]
    method, params, actor, idem = fake.seen[1]
    assert params == {"section": "admin", "server_print": P_ADMIN, "accept": True} and actor == agentcli.ACTOR
    out = capsys.readouterr()
    assert all(line in out.out for line in ask.describe(ADMIN_Q)), "согласие без показа вопроса"
    assert HOST in out.err, "приглашение не назвало имя шлюза"
    assert out.out.rstrip().endswith(ask.outcome(Answer(state="ok", section="admin", accepted=True))[1])


def test_without_a_terminal_accept_is_refused_and_nothing_is_called(capsys):
    fake = _Fake(_qs(ADMIN_Q), _ans("ok"))
    assert ask.main(["accept", "admin"], caller=_keyed(fake), stdin=io.StringIO(f"{HOST}\n")) == agentcli.RC_REFUSED
    out = capsys.readouterr()
    assert fake.seen == [] and out.out == "" and out.err


@pytest.mark.parametrize("typed", [f"{HOST}2\n", "\n", ""])
def test_a_wrong_name_answers_nothing(typed, capsys):
    fake = _Fake(_qs(ADMIN_Q), _ans("ok"))
    assert ask.main(["accept", "admin"], caller=_keyed(fake), stdin=_Tty(typed)) == agentcli.RC_REFUSED
    assert fake.ops == ["gw.questions"], "ответ ушёл без подтверждения"


def test_keep_needs_no_terminal_and_answers_the_print(capsys):
    fake = _Fake(_qs(UPLINK_Q), _ans("ok", "uplink", accepted=False))
    assert ask.main(["keep", "uplink"], caller=_keyed(fake), stdin=io.StringIO("")) == agentcli.RC_OK
    assert fake.seen[1][1] == {"section": "uplink", "server_print": P_UPLINK, "accept": False}
    assert capsys.readouterr().out.rstrip().endswith(
        ask.outcome(Answer(state="ok", section="uplink", accepted=False))[1])


def test_an_already_decided_answer_has_its_own_code(capsys):
    fake = _Fake(_qs(ADMIN_Q), _ans("stale", accepted=False))
    assert ask.main(["keep", "admin"], caller=_keyed(fake)) == ask.RC_STALE
    out = capsys.readouterr()
    assert ask.outcome(Answer(state="stale", section="admin", accepted=False))[1] in out.err
    assert ask.RC_STALE not in (agentcli.RC_OK, agentcli.RC_REFUSED, agentcli.RC_USAGE, agentcli.RC_ABSENT)


def test_a_question_not_in_the_list_is_already_decided_and_nothing_is_answered(capsys):
    fake = _Fake(_qs(UPLINK_Q))
    assert ask.main(["accept", "admin"], caller=_keyed(fake), stdin=_Tty(f"{HOST}\n")) == ask.RC_STALE
    assert fake.ops == ["gw.questions"]
    assert capsys.readouterr().err


@pytest.mark.parametrize("state, why", [("busy", ""), ("failed", "DUMMY: bound elsewhere")])
def test_busy_and_failed_are_refusals(state, why, capsys):
    fake = _Fake(_qs(ADMIN_Q), _ans(state, why=why))
    assert ask.main(["accept", "admin"], caller=_keyed(fake), stdin=_Tty(f"{HOST}\n")) == agentcli.RC_REFUSED
    err = capsys.readouterr().err
    assert ask.outcome(Answer(state=state, section="admin", accepted=True, why=why))[1] in err  # type: ignore[arg-type]
    if why:
        assert why in err


@pytest.mark.parametrize("argv", [["accept"], ["accept", "foo"], ["maybe", "admin"], ["accept", "admin", "x"],
                                  ["keep"]])
def test_a_malformed_command_is_a_usage_error_and_calls_nothing(argv, capsys):
    fake = _Fake()
    assert ask.main(argv, caller=_keyed(fake), stdin=_Tty(f"{HOST}\n")) == agentcli.RC_USAGE
    assert fake.seen == [] and capsys.readouterr().err


def test_every_section_of_the_contract_is_accepted_by_name():
    for section in ask.SECTIONS:
        assert ask.parse(["keep", section]) == (False, section)
        assert f"ask accept {section}," in ask.how(section) and ask.how(section).endswith(f"ask keep {section}")


def test_a_refusal_names_the_terminal_of_the_gateway(capsys):
    denied = RemoteError("denied", {"why": "role"}, via="agent")
    assert ask.main([], caller=_keyed(_Fake(denied))) == agentcli.RC_REFUSED
    assert capsys.readouterr().err.strip() == agentcli.refusal("gw.questions", denied, host=ask.HOST)
    assert agentcli.refusal("x.y", denied) != agentcli.refusal("x.y", denied, host=ask.HOST), \
        "отказ на шлюзе называет терминал сервера"


def test_a_refused_read_before_an_answer_names_the_read_and_answers_nothing(capsys):
    denied = RemoteError("denied", {"why": "role"}, via="agent")
    fake = _Fake(denied)
    assert ask.main(["keep", "admin"], caller=_keyed(fake)) == agentcli.RC_REFUSED
    assert fake.ops == ["gw.questions"]
    assert capsys.readouterr().err.strip() == agentcli.refusal("gw.questions", denied, host=ask.HOST)


@pytest.mark.parametrize("role, gateway", [("gateway", True), ("client", False)])
def test_call_names_the_terminal_of_its_role(role, gateway, monkeypatch, capsys):
    """`call` — общий инструмент: на шлюзе отказ называет терминал шлюза, на сервере — как прежде."""
    from awgbot.common import config
    from tools import call
    monkeypatch.setattr(config, "ROLE", role)
    denied = RemoteError("denied", {"why": "role"}, via="agent")
    assert call.main(["gw.health"], caller=_keyed(_Fake(denied))) == agentcli.RC_REFUSED
    want = agentcli.refusal("gw.health", denied, host=ask.HOST) if gateway else agentcli.refusal("gw.health", denied)
    assert capsys.readouterr().err.strip() == want


def test_no_socket_is_absent(tmp_path, capsys, monkeypatch):
    path = str(tmp_path / "run" / "agent.sock")
    real = agentcli.connect
    monkeypatch.setattr(agentcli, "connect", lambda: real(path))
    assert ask.main([]) == agentcli.RC_ABSENT
    assert repair.main([]) == agentcli.RC_ABSENT
    assert path in capsys.readouterr().err


def test_an_answer_lost_on_the_way_is_repeated_under_the_same_key():
    lost = RemoteError("unavailable", {"op": "gw.answer", "why": "io"}, via="agent")
    fake = _Fake(_qs(ADMIN_Q), lost, _ans("ok", accepted=False))
    assert ask.main(["keep", "admin"], caller=_keyed(fake)) == agentcli.RC_OK
    assert fake.ops == ["gw.questions", "gw.answer", "gw.answer"] and fake.seen[1] == fake.seen[2]


# ── repair ──────────────────────────────────────────────────────────────────

def test_repair_calls_the_operation_and_says_it_is_done(capsys):
    fake = _Fake(codec.encode(Repaired, Repaired(ok=True)))
    assert repair.main([], caller=_keyed(fake)) == agentcli.RC_OK
    assert fake.ops == [repair.OP]
    out = capsys.readouterr()
    assert out.out.strip() and out.err == ""


def test_a_failed_repair_names_the_reason_with_code_one(capsys):
    fake = _Fake(codec.encode(Repaired, Repaired(ok=False, why="DUMMY: unit failed")))
    assert repair.main([], caller=_keyed(fake)) == agentcli.RC_REFUSED
    assert "DUMMY: unit failed" in capsys.readouterr().err


def test_repair_takes_no_arguments(capsys):
    fake = _Fake()
    assert repair.main(["now"], caller=_keyed(fake)) == agentcli.RC_USAGE
    assert fake.seen == []


def test_health_is_served_as_json_by_call(capsys):
    """`awg-bot call gw.health` — общий инструмент: ответ договора JSON-ом."""
    from tools import call
    wire = codec.encode(Health, Health(link_up=True, handshake_age_s=12, egress_ok=None, checks=[],
                                       at="2026-11-12T12:00:00+03:00"))  # type: ignore[arg-type]
    fake = _Fake(wire)
    assert call.main(["gw.health"], caller=_keyed(fake)) == agentcli.RC_OK
    import json
    assert json.loads(capsys.readouterr().out)["link_up"] is True and fake.ops == ["gw.health"]


# ── awg-bot.sh ──────────────────────────────────────────────────────────────

def _func(text: str, name: str) -> str:
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", text, re.S | re.M)
    if m is None:
        m = re.search(rf"^{re.escape(name)}\(\) *\{{[^\n]*\}}$", text, re.M)
    assert m, f"нет функции {name}()"
    return m.group(0)


def _run_verb(tmp_path, verb: str, *, gateway: bool) -> tuple[subprocess.CompletedProcess, list[str]]:
    inst = tmp_path / "opt"
    (inst / "venv" / "bin").mkdir(parents=True)
    log = tmp_path / "py.log"
    log.write_text("", encoding="utf-8")
    py = inst / "venv" / "bin" / "python"
    py.write_text(f'#!/bin/sh\necho "cwd=$(pwd) argv=$*" >> "{log}"\nexit 4\n', encoding="utf-8")
    py.chmod(0o755)
    src = flat()
    prog = ("set -euo pipefail\n"
            f'INSTALL_DIR="{inst}"; ENV_FILE=e; CONF_DIR=c; DATA_DIR=d\n'
            f'require_root() {{ echo "root-checked" >> "{log}"; }}\n'
            f'is_gateway_role() {{ {"true" if gateway else "false"}; }}\n'
            f'die() {{ echo "die" >> "{log}"; printf "%s\\n" "$*" >&2; exit 1; }}\n'
            + _func(src, "agent_tool") + "\n" + _func(src, "gateway_tool") + "\n" + _func(src, f"cmd_{verb}") + "\n"
            + f'cmd_{verb} sub "two words"\n')
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"})
    return r, log.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("verb", ["ask", "repair"])
def test_the_gateway_verbs_need_root_and_run_their_module_from_the_install_dir(tmp_path, verb):
    r, lines = _run_verb(tmp_path, verb, gateway=True)
    assert r.returncode == 4, r.stderr                   # код команды — наружу
    assert lines[0] == "root-checked" and "die" not in lines, lines      # root — до чтения роли установки
    assert lines[-1] == f"cwd={tmp_path / 'opt'} argv=-m tools.{verb} sub two words", lines
    assert re.search(rf"^\s{{4}}{verb}\)\s+cmd_{verb} \"\$@\" ;;$", flat(), re.M)


@pytest.mark.parametrize("verb", ["ask", "repair"])
def test_on_the_server_the_gateway_verbs_refuse_without_running_the_tool(tmp_path, verb):
    r, lines = _run_verb(tmp_path, verb, gateway=False)
    assert r.returncode == 1 and verb in r.stderr
    assert lines == ["root-checked", "die"], lines


@pytest.mark.parametrize("verb", ["ask", "repair"])
def test_the_help_names_the_gateway_verbs(verb):
    src = flat()
    usage = _func(src, "usage")
    assert re.search(rf"^  awg-bot {verb}\b", usage, re.M), f"справка не называет {verb}"
