"""`tools/adapter.py` — токен бота шагом установки и `awg-bot reconfigure --bot`: вызов идёт проводом (кадр, классы
клиентов, акторы, кодек) к подставному исполнителю договора канала Telegram.

Цена ошибки: токен в argv, окружении или выводе — секрет бота виден любому `ps` и журналу; шаг без повтора на неверном
токене — установка обрывается на опечатке; «принят» на непроверенном токене — установка кончается ботом, который не
отвечает, а первого администратора назначить нечем.
"""
from __future__ import annotations

import os
import pty
import select
import sys
from pathlib import Path

import pytest

from awgbot.agent.access.model import rule_of
from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import NO_FILE, TOKEN, Adapter
from awgbot.agent.identity import api as identity_api
from awgbot.agent.identity.model import Participant
from awgbot.agent.serve import ACTORS, CLASSES, VIA_CLASSES
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from tools import adapter as cli
from tools import agentcli

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"
GOOD = "123456789:" + "DUMMY" * 7
BAD = "DUMMY" * 5
BOT = Adapter(on=True, number=123456789, handle="awg_test_bot", name="Test")


def token_err(check: str) -> ApiError:
    return ApiError("failed", {"why": TOKEN, "check": check})


class Tg(telegram_api.Api):
    """Модуль канала агента по договору: исходы `adapter_put` по очереди; при каждом вызове — где был токен."""

    def __init__(self, *outcomes: Adapter | ApiError, on: tuple[Adapter | ApiError, ...] = ()) -> None:
        self.outcomes = list(outcomes)
        self.on = list(on)
        self.got: list[str] = []
        self.leaks: list[str] = []
        self.ons = 0

    def adapter_on(self) -> Adapter:
        self.ons += 1
        out = self.on.pop(0)
        if isinstance(out, ApiError):
            raise out
        return out

    def adapter_put(self, token: str) -> Adapter:
        self.got.append(token)
        if any(token in a for a in sys.argv):
            self.leaks.append("argv")
        if any(token in v for v in os.environ.values()):
            self.leaks.append("environ")
        out = self.outcomes.pop(0)
        if isinstance(out, ApiError):
            raise out
        return out


class Ident(identity_api.Api):
    """`identity.admin` по договору: администратора нет, или ответа нет."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.asked = 0

    def admin(self) -> Participant | None:
        self.asked += 1
        if self.fail:
            raise ApiError("unavailable", {"why": "DUMMY"})
        return None


class Tty:
    """Терминал человека: ответы по очереди; кончились — конец ввода."""

    def __init__(self, secrets: list[str], lines: list[str] | None = None) -> None:
        self.secrets, self.lines = list(secrets), list(lines or [])
        self.asked = 0

    def secret(self, prompt: str) -> str:
        self.asked += 1
        if not self.secrets:
            raise EOFError
        return self.secrets.pop(0)

    def line(self, prompt: str) -> str:
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


class Gone:
    """Агент не принимает соединение."""
    via = "agent"

    def call(self, method, params=None, **_kw):
        raise RemoteError("unavailable", {"why": "connect"}, via="agent")


def _classes(api: type, module: str, op: str) -> frozenset[str]:
    r = rule_of(getattr(api, op))
    assert r is not None and (r.roles or r.anyone), f"{module}.{op} с провода не открыта"
    return frozenset().union(*(VIA_CLASSES[v] for v in r.via)) if r.via else CLASSES


def _caller(tg: Tg, ident: Ident | None = None) -> agentcli.Keyed:
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"cli"}), actor_rules=ACTORS)
    disp.add("channels.telegram", telegram_api.Api, tg, only=frozenset({"adapter_put", "adapter_on"}),
             clients={f"channels.telegram.{op}": _classes(telegram_api.Api, "channels.telegram", op)
                      for op in ("adapter_put", "adapter_on")})
    if ident is not None:
        disp.add("identity", identity_api.Api, ident, only=frozenset({"admin"}),
                 clients={"identity.admin": _classes(identity_api.Api, "identity", "admin")})
    return agentcli.Keyed(InProc(disp, client="cli", part="cli", via="agent"), SOCK, sleep=lambda _s: None)


def _run(capsys, tg: Tg | None, tty: Tty | None, *argv: str):
    caller = _caller(tg) if tg is not None else agentcli.Keyed(Gone(), SOCK)  # type: ignore[arg-type]
    rc = cli.main(list(argv or ["put"]), caller=caller, tty=tty)
    out = capsys.readouterr()
    return rc, out.out, out.err


# ── исходы ───────────────────────────────────────────────────────────────────

def test_an_accepted_token_names_the_bot_and_goes_only_as_the_call_parameter(capsys):
    tg = Tg(BOT)
    rc, out, err = _run(capsys, tg, Tty([GOOD]))
    assert rc == agentcli.RC_OK and BOT.handle in out
    assert tg.got == [GOOD] and tg.leaks == []
    assert GOOD not in out + err, "токен в выводе"


@pytest.mark.parametrize("check", ["shape", "refused"])
def test_a_token_not_in_shape_or_not_accepted_is_asked_again(capsys, check):
    shaped = "987654321:" + "DUMMY" * 7                  # по форме команды: отказ формы — у агента
    tg = Tg(token_err(check), BOT)
    tty = Tty([shaped, GOOD])
    rc, out, err = _run(capsys, tg, tty)
    assert rc == agentcli.RC_OK and err and BOT.handle in out
    assert tg.got == [shaped, GOOD] and tty.asked == 2


def test_an_empty_answer_is_asked_again_without_calling_the_agent(capsys):
    tg = Tg(BOT)
    tty = Tty(["", GOOD])
    rc, _out, err = _run(capsys, tg, tty)
    assert rc == agentcli.RC_OK and err and tg.got == [GOOD] and tty.asked == 2


def test_an_unchecked_token_is_retried_as_it_is_on_yes(capsys):
    tg = Tg(token_err("unreachable"), BOT)
    tty = Tty([GOOD], ["y"])
    rc, out, _err = _run(capsys, tg, tty)
    assert rc == agentcli.RC_OK and BOT.handle in out
    assert tg.got == [GOOD, GOOD] and tty.asked == 1, "повтор — тем же токеном, без нового ввода"


@pytest.mark.parametrize("lines", [["n"], []], ids=["no", "eof"])
def test_an_unchecked_token_without_a_retry_ends_the_step_unaccepted(capsys, lines):
    tg = Tg(token_err("unreachable"))
    rc, out, err = _run(capsys, tg, Tty([GOOD], lines))
    assert rc == agentcli.RC_REFUSED and err and not out and tg.got == [GOOD]


def test_a_host_service_refusal_is_said_in_words_and_not_repeated(capsys):
    tg = Tg(ApiError("unavailable", {"via": "core", "op": "unit.adapter_put", "code": "failed"}))
    rc, out, err = _run(capsys, tg, Tty([GOOD, GOOD]))
    assert rc == cli.RC_CORE and err and not out and tg.got == [GOOD], "служба хоста не ответила — не отказ токена"


def test_another_agent_refusal_is_not_the_host_service_code(capsys):
    tg = Tg(ApiError("denied", {"why": "class"}))
    rc, _out, err = _run(capsys, tg, Tty([GOOD]))
    assert rc == agentcli.RC_REFUSED and err


@pytest.mark.parametrize("typed", ["123:DUMMY", "123456789:" + "D" * 200], ids=["short", "long"])
def test_input_shorter_or_longer_than_a_token_is_asked_again_and_not_shown(capsys, typed):
    tg = Tg(BOT)
    tty = Tty([typed, GOOD])
    rc, out, err = _run(capsys, tg, tty)
    assert rc == agentcli.RC_OK and tty.asked == 2 and tg.got == [GOOD], "ввод не той длины оборвал шаг"
    assert typed not in out + err and "Traceback" not in err


def test_the_end_of_input_at_the_token_prompt_ends_the_step(capsys):
    tg = Tg()
    rc, _out, err = _run(capsys, tg, Tty([]))
    assert rc == agentcli.RC_REFUSED and err and tg.got == []


def test_without_the_agent_socket_the_token_is_not_even_asked(capsys, monkeypatch):
    def gone() -> agentcli.Keyed:
        raise agentcli.Absent(SOCK, missing=True)
    monkeypatch.setattr(agentcli, "connect", gone)
    tty = Tty([GOOD])
    rc = cli.main(["put"], tty=tty)
    err = capsys.readouterr().err
    assert rc == agentcli.RC_ABSENT and err and tty.asked == 0


def test_an_agent_that_stops_answering_is_absent_in_words(capsys):
    rc, _out, err = _run(capsys, None, Tty([GOOD]))
    assert rc == agentcli.RC_ABSENT and err


def test_without_a_terminal_the_step_is_refused_and_nothing_is_called(capsys, monkeypatch):
    monkeypatch.setattr(cli, "open_tty", lambda: None)
    tg = Tg(BOT)
    rc, out, err = _run(capsys, tg, None)
    assert rc == agentcli.RC_REFUSED and err and not out and tg.got == []


@pytest.mark.parametrize("argv", [["set"], ["put", GOOD]])
def test_anything_but_put_is_usage_and_a_token_in_the_arguments_is_not_taken(capsys, argv):
    tg = Tg(BOT)
    rc, _out, err = _run(capsys, tg, Tty([GOOD]), *argv)
    assert rc == agentcli.RC_USAGE and err and tg.got == []


def test_the_tool_reads_neither_the_environment_nor_the_arguments_for_the_token():
    src = (Path(cli.__file__)).read_text(encoding="utf-8")
    assert "environ" not in src and "getenv" not in src
    assert src.count("sys.argv") == 1 and 'args not in (["put"], ["put", "--keep"])' in src


def test_the_terminal_operation_is_open_to_the_terminal_only():
    assert _classes(telegram_api.Api, "channels.telegram", "adapter_put") == frozenset({"cli"})
    assert _classes(telegram_api.Api, "channels.telegram", "adapter_on") == frozenset({"cli"})


# ── терминал ─────────────────────────────────────────────────────────────────

def test_a_real_terminal_opens_and_answers(monkeypatch):
    """Терминал не перематывается: буферное открытие на чтение и запись на нём падало, и шаг шёл как без терминала."""
    master, slave = pty.openpty()
    term = None
    try:
        monkeypatch.setattr(cli, "TTY", os.ttyname(slave))
        term = cli.open_tty()
        assert term is not None, "настоящий терминал не открылся"
        os.write(master, b" y \n")
        assert term.line("DUMMY?") == "y"
        said = b""                                       # эхо ввода и вопрос ядро отдаёт и одним чтением, и двумя
        while b"DUMMY?" not in said and select.select([master], [], [], 5)[0]:
            said += os.read(master, 1024)
        assert b"DUMMY?" in said, "вопрос не ушёл на терминал"
        monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "DUMMY-SECRET")
        assert term.secret("DUMMY") == "DUMMY-SECRET"
    finally:
        if term is not None:
            term._f.close()                              # type: ignore[attr-defined]
        os.close(slave)
        os.close(master)


def test_no_terminal_device_is_no_terminal(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "TTY", str(tmp_path / "absent"))
    assert cli.open_tty() is None


# ── файл токена на месте: «оставить?» ───────────────────────────────────────

def _keep(capsys, tg: Tg, tty: Tty):
    return _run(capsys, tg, tty, "put", "--keep")


def test_keeping_the_lying_token_raises_the_bot_without_asking_for_one(capsys):
    tg = Tg(on=(BOT,))
    tty = Tty([], ["y"])
    rc, out, _err = _keep(capsys, tg, tty)
    assert rc == agentcli.RC_OK and BOT.handle in out
    assert tg.ons == 1 and tg.got == [] and tty.asked == 0


def test_not_keeping_goes_the_token_way(capsys):
    tg = Tg(BOT)
    rc, _out, _err = _keep(capsys, tg, Tty([GOOD], ["n"]))
    assert rc == agentcli.RC_OK and tg.ons == 0 and tg.got == [GOOD]


@pytest.mark.parametrize("why", [ApiError("failed", {"why": NO_FILE}), token_err("refused")], ids=["no-file", "refused"])
def test_a_lying_token_that_does_not_do_goes_the_token_way(capsys, why):
    tg = Tg(BOT, on=(why,))
    rc, _out, err = _keep(capsys, tg, Tty([GOOD], ["y"]))
    assert rc == agentcli.RC_OK and err and tg.ons == 1 and tg.got == [GOOD]


def test_a_lying_token_unchecked_is_retried_or_ends_the_step(capsys):
    tg = Tg(on=(token_err("unreachable"), BOT))
    rc, _out, _err = _keep(capsys, tg, Tty([], ["y", "y"]))
    assert rc == agentcli.RC_OK and tg.ons == 2
    tg = Tg(on=(token_err("unreachable"),))
    rc, out, err = _keep(capsys, tg, Tty([], ["y", "n"]))
    assert rc == agentcli.RC_REFUSED and err and not out and tg.got == []


def test_keeping_when_the_host_service_does_not_answer_is_its_code(capsys):
    tg = Tg(on=(ApiError("unavailable", {"via": "core", "op": "unit.adapter_on", "code": "timeout"}),))
    rc, _out, err = _keep(capsys, tg, Tty([GOOD], ["y"]))
    assert rc == cli.RC_CORE and err and tg.got == []


def test_without_keep_nothing_asks_whether_to_keep(capsys):
    tg = Tg(BOT)
    rc, _out, _err = _run(capsys, tg, Tty([GOOD], []))
    assert rc == agentcli.RC_OK and tg.ons == 0


# ── отказ ролью до администратора — одно место слов ─────────────────────────

def test_a_role_refusal_before_the_admin_names_the_admin_code_command():
    ident = Ident()
    caller = _caller(Tg(), ident)
    e = RemoteError("denied", {"why": "role"}, via="agent")
    plain = agentcli.refusal("firewall.filter", e)
    hinted = agentcli.refusal("firewall.filter", e, caller=caller)
    assert ident.asked == 1 and hinted != plain and "awg-bot admin code" in hinted


def test_a_role_refusal_before_the_admin_on_the_gateway_names_the_connection_and_not_the_code(monkeypatch):
    e = RemoteError("denied", {"why": "role"}, via="agent")
    server = agentcli.refusal("firewall.filter", e, caller=_caller(Tg(), Ident()))
    monkeypatch.setattr(agentcli, "where", lambda: "шлюза")
    gateway = agentcli.refusal("firewall.filter", e, host="шлюза", caller=_caller(Tg(), Ident()))
    assert gateway != server and "awg-bot admin code" not in gateway


def test_the_first_admin_code_hint_names_its_own_term():
    from awgbot.agent.identity.model import ADMIN_CODE_S, ADMIN_FIRST_CODE_S
    from tools import admin
    assert ADMIN_FIRST_CODE_S != ADMIN_CODE_S
    assert admin._span(ADMIN_FIRST_CODE_S) in admin._hint("first")
    assert admin._span(ADMIN_CODE_S) not in admin._hint("first")
    assert admin._span(ADMIN_CODE_S) in admin._hint("add") and admin._span(ADMIN_CODE_S) in admin._hint("replace")


def test_a_role_refusal_keeps_its_words_when_the_admin_is_not_known():
    caller = _caller(Tg(), Ident(fail=True))
    e = RemoteError("denied", {"why": "role"}, via="agent")
    assert agentcli.refusal("firewall.filter", e, caller=caller) == agentcli.refusal("firewall.filter", e)


def test_a_token_off_the_form_is_refused_before_the_check_line_and_without_a_call(capsys):
    """«Проверяю токен…» — только перед вызовом агента: токен не по форме отвергается в команде сразу."""
    class Term:
        def __init__(self) -> None:
            self.answers = [BAD, GOOD]

        def secret(self, prompt: str) -> str:
            return self.answers.pop(0)

        def line(self, prompt: str) -> str:
            raise EOFError

    tg = Tg(BOT)
    assert cli._put(tg, Term(), None) == agentcli.RC_OK      # type: ignore[arg-type]
    said = capsys.readouterr()
    text = said.out + said.err
    assert tg.got == [GOOD], "токен не по форме ушёл агенту"
    assert text.count(cli.CHECKING) == 1 and text.index(cli.SHAPE) < text.index(cli.CHECKING)
