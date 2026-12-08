"""`tools/restore.py` — `awg-bot restore <файл>`: вызов идёт проводом (кадр, классы клиентов, акторы, кодек,
дескриптор) к подставному исполнителю договора копий агента.

Цена ошибки: восстановление стартует без набранного слова — данные сервера заменены по опечатке; копия по ссылке
открыта от root — команда читает чужой файл; при лежащем агенте команда что-то трогает или молчит кодом 0; фраза
копии — в argv, окружении или выводе; отказ от запуска оставляет отложенную копию с ключами на диске.
"""
from __future__ import annotations

import os
import re
import signal
import sys
from dataclasses import replace

import pytest

from awgbot.agent.access.model import rule_of
from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import (FileName, Fingerprint, Inspection, Phrase, RestorePlan, RestoreReady, RestoreUnit,
                                        SlotPlan)
from awgbot.agent.serve import ACTORS, CLASSES, CLOSING, VIA_CLASSES
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Fd
from tools import agentcli
from tools import restore as cli

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"
PHRASE = "DUMMY-phrase-of-copies"
FP = "0123456789ab"
UNIT = "awg-bot-restore-0123abcd"
COPY = b"AWGBK1P" + b"\x5a" * 64
OPS = ("inspect", "restore_ready", "restore", "restore_drop")


def plan() -> RestorePlan:
    return RestorePlan(line="same", empty=False, slots=[], replaced_profiles=0, replaced_devices=0,  # type: ignore[arg-type]
                       expired_now=0, host_copy="vpn.example.org", host_cur="vpn.example.org",  # type: ignore[arg-type]
                       first_slot_back=False, version="5.0.0", created_at="2026-11-01T12:00:00+03:00")  # type: ignore[arg-type]


class Bk(backups_api.Api):
    """Модуль копий агента по договору: что пришло и в каком порядке."""

    def __init__(self, *, inspect: ApiError | None = None, ready: RestoreReady | None = None) -> None:
        self.inspect_err = inspect
        self.ready_got = ready or RestoreReady(running=False, file=True, busy=False)
        self.calls: list[str] = []
        self.blob = b""
        self.name = ""
        self.phrase: str | None = "unset"
        self.leaks: list[str] = []

    def inspect(self, blob: Fd, filename: FileName = "", phrase: Phrase | None = None) -> Inspection:
        self.calls.append("inspect")
        with os.fdopen(blob, "rb") as f:
            self.blob = f.read()
        self.name, self.phrase = filename, phrase
        if phrase and any(phrase in a for a in sys.argv):
            self.leaks.append("argv")
        if phrase and any(phrase in v for v in os.environ.values()):
            self.leaks.append("environ")
        if self.inspect_err is not None:
            raise self.inspect_err
        return Inspection(fp=FP, created_at="2026-11-01T12:00:00+03:00", plan=plan())  # type: ignore[arg-type]

    def restore_ready(self, fp: Fingerprint) -> RestoreReady:
        self.calls.append("restore_ready")
        return self.ready_got

    def restore(self, fp: Fingerprint) -> RestoreUnit:
        self.calls.append("restore")
        return RestoreUnit(UNIT)

    def restore_drop(self, fp: Fingerprint) -> None:
        self.calls.append("restore_drop")


class Tty:
    def __init__(self, secrets: list[str], lines: list[str] | None = None) -> None:
        self.secrets, self.lines = list(secrets), list(lines or [])

    def secret(self, prompt: str) -> str:
        if not self.secrets:
            raise EOFError
        return self.secrets.pop(0)

    def line(self, prompt: str) -> str:
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


class Gone:
    """Агент не принимает соединение; сколько раз к нему шли."""
    via = "agent"

    def __init__(self) -> None:
        self.tried = 0

    def call(self, method, params=None, **_kw):
        self.tried += 1
        raise RemoteError("unavailable", {"why": "connect"}, via="agent")


def _classes(op: str) -> frozenset[str]:
    r = rule_of(getattr(backups_api.Api, op))
    assert r is not None and r.roles, f"backups.{op} с провода не открыта"
    return frozenset().union(*(VIA_CLASSES[v] for v in r.via)) if r.via else CLASSES


def _caller(bk: Bk) -> agentcli.Keyed:
    disp = Dispatcher(classes=CLASSES, primary=frozenset({"cli"}), actor_rules=ACTORS)
    disp.add("backups", backups_api.Api, bk, only=frozenset(OPS),
             clients={f"backups.{op}": _classes(op) for op in OPS})
    return agentcli.Keyed(InProc(disp, client="cli", part="cli", via="agent"), SOCK, sleep=lambda _s: None)


@pytest.fixture
def copy(tmp_path):
    p = tmp_path / "awg-bot-backup-20261101_120000.tgz.enc"
    p.write_bytes(COPY)
    return p


def _run(capsys, caller, tty, *argv):
    rc = cli.main([str(a) for a in argv], caller=caller, tty=tty)
    out = capsys.readouterr()
    return rc, out.out, out.err


# ── удача ────────────────────────────────────────────────────────────────────

def test_the_typed_word_starts_the_restore_and_the_unit_is_the_only_output(capsys, copy):
    bk = Bk()
    rc, out, err = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_OK
    assert bk.calls == ["inspect", "restore_ready", "restore"], bk.calls
    assert out == UNIT + "\n", "в выводе не одно имя юнита — обёртка не найдёт, за чем следить"
    assert err, "план и слова не показаны"
    assert bk.blob == COPY and bk.name == copy.name, "агенту ушёл не тот файл"
    assert bk.phrase == PHRASE and bk.leaks == []
    assert PHRASE not in out + err, "фраза в выводе"


def test_an_empty_phrase_asks_the_agent_to_use_the_phrase_of_the_server(capsys, copy):
    bk = Bk()
    _run(capsys, _caller(bk), Tty([""], [cli.WORD]), copy)
    assert bk.phrase is None, "пустая фраза ушла агенту строкой"


# ── отказы до агента ─────────────────────────────────────────────────────────

def test_the_agent_down_is_code_3_and_nothing_else_is_called(capsys, copy):
    gone = Gone()
    rc, out, err = _run(capsys, agentcli.Keyed(gone, SOCK), Tty([PHRASE], [cli.WORD]), copy)  # type: ignore[arg-type]
    assert rc == agentcli.RC_ABSENT == 3 and err and not out
    assert gone.tried == 1, "после отказа соединения команда пошла дальше"


def test_without_a_terminal_nothing_is_called(capsys, copy, monkeypatch):
    bk = Bk()
    monkeypatch.setattr(cli.adapter, "open_tty", lambda: None)
    rc, out, err = _run(capsys, _caller(bk), None, copy)
    assert rc == agentcli.RC_REFUSED and err and not out and bk.calls == []


def test_a_link_is_refused_before_the_agent(capsys, copy, tmp_path):
    link = tmp_path / "link.tgz.enc"
    link.symlink_to(copy)
    gone = Gone()
    rc, out, err = _run(capsys, agentcli.Keyed(gone, SOCK), Tty([PHRASE], [cli.WORD]), link)  # type: ignore[arg-type]
    assert rc == agentcli.RC_REFUSED and err and not out
    assert gone.tried == 0, "файл по ссылке ушёл к агенту"


@pytest.mark.parametrize("kind", ["missing", "directory", "fifo"])
def test_not_a_regular_file_is_refused_before_the_agent(capsys, tmp_path, kind):
    path = tmp_path / "x.tgz.enc"
    if kind == "directory":
        path.mkdir()
    elif kind == "fifo":
        os.mkfifo(path)
    gone = Gone()
    rc, _out, err = _run(capsys, agentcli.Keyed(gone, SOCK), Tty([PHRASE], [cli.WORD]), path)  # type: ignore[arg-type]
    assert rc == agentcli.RC_REFUSED and err and gone.tried == 0


@pytest.mark.parametrize("argv", [[], ["a", "b"], ["--yes"]], ids=["none", "two", "flag"])
def test_wrong_arguments_are_usage(capsys, argv):
    gone = Gone()
    rc, _out, err = _run(capsys, agentcli.Keyed(gone, SOCK), Tty([]), *argv)  # type: ignore[arg-type]
    assert rc == agentcli.RC_USAGE and err and gone.tried == 0


# ── отказы после осмотра ─────────────────────────────────────────────────────

@pytest.mark.parametrize("typed", ["", "yes", "Restore", "restore now"])
def test_another_word_does_not_start_and_drops_the_deferred_copy(capsys, copy, typed):
    bk = Bk()
    rc, out, err = _run(capsys, _caller(bk), Tty([PHRASE], [typed]), copy)
    assert rc == agentcli.RC_REFUSED and err and not out
    assert "restore" not in bk.calls, "восстановление запущено без набранного слова"
    assert bk.calls[-1] == "restore_drop", "отложенная копия осталась на диске"


def test_the_end_of_input_at_the_word_drops_the_copy(capsys, copy):
    bk = Bk()
    rc, _out, _err = _run(capsys, _caller(bk), Tty([PHRASE], []), copy)
    assert rc == agentcli.RC_REFUSED and bk.calls == ["inspect", "restore_drop"]


def test_a_refused_inspection_is_said_and_nothing_starts(capsys, copy):
    bk = Bk(inspect=ApiError("failed", {"why": "wrong_phrase"}))
    rc, out, err = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_REFUSED and err and not out and bk.calls == ["inspect"]


@pytest.mark.parametrize("ready", [RestoreReady(running=True, file=False, busy=False),
                                   RestoreReady(running=False, file=False, busy=False),
                                   RestoreReady(running=False, file=True, busy=True)],
                         ids=["running", "no_file", "busy"])
def test_what_blocks_the_launch_is_said_and_nothing_starts(capsys, copy, ready):
    bk = Bk(ready=ready)
    rc, out, err = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_REFUSED and err and not out
    assert "restore" not in bk.calls and bk.calls[-1] == "restore_drop"


def test_the_plan_words_are_shared_with_the_chat():
    """Слова плана — общая функция показа: терминал берёт её, а не свои."""
    from awgbot.render import restore as words
    assert cli.plan_lines is words.plan_lines
    lines = words.plan_lines(plan(), "01.11.26 12:00")
    assert len(lines) == 2 and "5.0.0" in lines[0], lines


# ── доводка: размер, обрыв после запуска, слова запуска ──────────────────────

class _Breaks:
    """Связь, которая рвётся на одном вызове: остальные — к подставному модулю копий."""
    via = "agent"

    def __init__(self, inner, method, exc):
        self.inner, self.method, self.exc = inner, method, exc

    def call(self, method, params=None, **kw):
        if method == self.method:
            raise self.exc
        return self.inner.call(method, params, **kw)


class BkFail(Bk):
    def __init__(self, err, **kw):
        super().__init__(**kw)
        self.err = err

    def restore(self, fp: Fingerprint) -> RestoreUnit:
        self.calls.append("restore")
        raise self.err


def test_a_file_over_the_limit_is_refused_before_the_agent(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "COPY_IN_MAX", 8)
    path = tmp_path / "big.tgz.enc"
    path.write_bytes(COPY)
    gone = Gone()
    rc, out, err = _run(capsys, agentcli.Keyed(gone, SOCK), Tty([PHRASE], [cli.WORD]), path)  # type: ignore[arg-type]
    assert rc == agentcli.RC_REFUSED and err and not out and gone.tried == 0


@pytest.mark.parametrize("err", [ApiError("timeout", {}), ApiError("failed", {"why": "interrupted"}),
                                 ApiError("failed", {"why": "launch", "host": {"code": "timeout"}})],
                         ids=["timeout", "interrupted", "launch_timeout"])
def test_no_answer_after_the_launch_was_sent_is_code_4_and_the_copy_stays(capsys, copy, err):
    bk = BkFail(err)
    rc, out, errtext = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == cli.RC_UNKNOWN == 4 and not out and errtext
    assert bk.calls[-1] == "restore", "после ушедшего запуска отложенную копию убрали"


def test_a_break_after_the_launch_was_sent_is_code_4(capsys, copy):
    bk = Bk()
    inner = _caller(bk)
    link = _Breaks(inner, "backups.restore", agentcli.Absent(SOCK, False, sent=True))
    rc, out, err = _run(capsys, link, Tty([PHRASE], [cli.WORD]), copy)
    assert rc == 4 and not out and err


@pytest.mark.parametrize("err", [ApiError("failed", {"why": "launch", "host": {"code": "denied", "why": "copy"}}),
                                 ApiError("busy", {"why": "running"})], ids=["launch", "running"])
def test_a_refused_launch_says_why_and_drops_nothing_more(capsys, copy, err):
    bk = BkFail(err)
    rc, out, errtext = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_REFUSED and not out and errtext and bk.calls[-1] == "restore_drop"


def test_absent_between_inspect_and_restore_drops_by_own_print(capsys, copy):
    bk = Bk()
    link = _Breaks(_caller(bk), "backups.restore_ready", agentcli.Absent(SOCK, True))
    rc, out, _err = _run(capsys, link, Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_ABSENT and not out and bk.calls[-1] == "restore_drop"


def test_a_signal_before_the_launch_drops_the_copy(capsys, copy):
    class T(Tty):
        def line(self, prompt):
            raise cli.Interrupted
    bk = Bk()
    rc, out, _err = _run(capsys, _caller(bk), T([PHRASE]), copy)
    assert rc == agentcli.RC_REFUSED and not out and bk.calls == ["inspect", "restore_drop"]


def test_help_goes_to_stderr(capsys):
    rc, out, err = _run(capsys, None, None, "-h")
    assert rc == 0 and not out and err


def test_control_characters_are_cleaned_and_the_moment_has_its_zone():
    assert "\x1b" not in cli.quote("gw\x1b[2J")
    assert "(UTC" in cli.when("2026-11-01T12:00:00+03:00")


def test_a_break_after_the_inspection_was_sent_drops_the_copy(capsys, copy):
    """Осмотр ушёл и оборвался: копия могла лечь отложенной — команда её убирает; не ушёл — не трогает."""
    bk = Bk()
    link = _Breaks(_caller(bk), "backups.inspect", agentcli.Absent(SOCK, False, sent=True))
    rc, out, err = _run(capsys, link, Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_ABSENT and not out and err and bk.calls == ["restore_drop"]


class _Screen(Tty):
    """Терминал, как его видит человек: вопрос пишется туда же, куда слова команды."""

    def line(self, prompt: str) -> str:
        sys.stderr.write(prompt + " ")
        return super().line(prompt)


def test_one_empty_line_between_the_plan_and_the_question(capsys, copy):
    _rc, _out, err = _run(capsys, _caller(Bk()), _Screen([PHRASE], [cli.WORD]), copy)
    before = err[:err.index(cli.CONFIRM)]
    assert before.endswith("\n\n") and not before.endswith("\n\n\n"), repr(before[-80:])


# ── управляющие знаки, исход запуска, сигнал при запуске ─────────────────────

_CTRL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")
ESC = "\x1b[2J\x1b]0;DUMMY\x07"


def test_control_characters_from_the_refusal_data_do_not_reach_the_terminal(capsys, copy):
    bk = Bk(inspect=ApiError("failed", {"why": "too_old", "version": "4.2.0" + ESC}))
    rc, out, err = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_REFUSED and err and not _CTRL.search(out + err), repr(err)


class BkShown(Bk):
    """Осмотр с управляющими знаками в моменте копии и в имени шлюза."""

    def inspect(self, blob: Fd, filename: FileName = "", phrase: Phrase | None = None) -> Inspection:
        super().inspect(blob, filename, phrase)
        slot = SlotPlan(slot=1, case="same", name="gw" + ESC, label="", link_if="awg-gw1")  # type: ignore[arg-type]
        shown = replace(plan(), slots=[slot], created_at="")
        return Inspection(fp=FP, created_at="2026" + ESC, plan=shown)  # type: ignore[arg-type]


def test_control_characters_from_the_copy_do_not_reach_the_terminal(capsys, copy):
    rc, out, err = _run(capsys, _caller(BkShown()), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_OK and "gw" in err and "2026" in err, err
    assert not _CTRL.search(out + err), repr(err)
    assert not _CTRL.search(cli.when("x" + ESC)) and cli.when("") == "?"


@pytest.mark.parametrize("err", [ApiError("denied", {"why": "actor"}), ApiError("invalid", {"why": "fp"}),
                                 ApiError("failed", {"why": "no_file"}), ApiError("busy", {"why": "job"}),
                                 ApiError("failed", {"why": "launch", "host": {"code": "failed", "why": "spawn"}})],
                         ids=["denied", "invalid", "no_file", "busy", "launch_spawn"])
def test_an_explicit_refusal_of_the_launch_is_code_1_and_drops_the_copy(capsys, copy, err):
    bk = BkFail(err)
    rc, out, errtext = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_REFUSED and not out and errtext and bk.calls[-1] == "restore_drop", bk.calls


@pytest.mark.parametrize("err", [ApiError("busy", {"retry": True, "why": "running"}), ApiError("unavailable", {"why": "DUMMY"}),
                                 ApiError("failed", {"why": "launch", "host": {"code": "unavailable"}}),
                                 ApiError("failed", {"why": "DUMMY-unknown"})],
                         ids=["busy_retry", "unavailable", "launch_unavailable", "unnamed"])
def test_no_clear_answer_to_the_launch_is_code_4_and_the_copy_stays(capsys, copy, err):
    bk = BkFail(err)
    rc, out, errtext = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == cli.RC_UNKNOWN and not out and errtext and bk.calls[-1] == "restore", bk.calls


def test_a_launch_that_did_not_leave_is_code_3_and_touches_nothing(capsys, copy):
    bk = Bk()
    link = _Breaks(_caller(bk), "backups.restore", agentcli.Absent(SOCK, True, sent=False))
    rc, out, err = _run(capsys, link, Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_ABSENT and not out and err
    assert bk.calls == ["inspect", "restore_ready"], "к лежащему агенту пошли второй раз"


@pytest.mark.parametrize("method, called", [("backups.restore", ["inspect", "restore_ready"]),
                                             ("backups.inspect", [])], ids=["launch", "inspect"])
def test_a_closing_agent_is_code_3_not_an_unknown_outcome(capsys, copy, method, called):
    """Останавливающийся агент запрос не принял: исход известен — ничего не тронуто."""
    bk = Bk()
    closing = RemoteError("unavailable", {"why": CLOSING}, via="agent")
    link = agentcli.Keyed(_Breaks(_caller(bk), method, closing), SOCK, sleep=lambda _s: None)  # type: ignore[arg-type]
    rc, out, err = _run(capsys, link, Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_ABSENT and not out and err
    assert bk.calls == called, bk.calls


class BkSignalled(Bk):
    """Сигнал завершения приходит, пока агент запускает восстановление."""

    def restore(self, fp: Fingerprint) -> RestoreUnit:
        os.kill(os.getpid(), signal.SIGTERM)
        return super().restore(fp)


def test_a_signal_during_the_launch_waits_for_its_answer(capsys, copy):
    bk = BkSignalled()
    rc, out, _err = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_OK and out == UNIT + "\n", "сигнал при запуске потерял имя юнита"
    assert "restore_drop" not in bk.calls


def test_a_busy_host_on_the_launch_is_a_refusal_in_the_busy_words_not_an_unknown_outcome(capsys, copy):
    from awgbot.render.words import OCCUPIED
    bk = BkFail(ApiError("busy", {"why": "job"}))
    rc, out, errtext = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_REFUSED and OCCUPIED in errtext and cli.UNKNOWN_LAUNCH not in errtext, errtext


def test_a_running_restore_on_the_launch_is_told_as_running_and_not_as_a_busy_host(capsys, copy):
    from awgbot.render.restore import inspect_why
    from awgbot.render.words import OCCUPIED
    bk = BkFail(ApiError("busy", {"why": "running"}))
    rc, _out, errtext = _run(capsys, _caller(bk), Tty([PHRASE], [cli.WORD]), copy)
    assert rc == agentcli.RC_REFUSED and inspect_why("running", terminal=True) in errtext, errtext
    assert OCCUPIED not in errtext, "своё идущее восстановление названо занятостью хоста"
