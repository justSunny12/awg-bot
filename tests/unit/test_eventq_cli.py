"""Команда терминала `awg-bot events` (`tools/events.py`) против подставного агента: разбор,
последние события страницами, область, пустая очередь, ждущие с подтверждением показа только в
терминале, отказ и лежащий агент; ветка awg-bot.sh и справка.

- `events` и `--last/--area` агенту ничего не подтверждают: только чтения;
- `--last N` больше страницы — страницами вглубь по номеру, последнее внизу, без пропусков;
- `--pending` в терминале подтверждает ровно показанные строки и только после вывода; вывод не в
  терминал — показывает и не подтверждает, о чём строка в stderr; вывод, оборвавшийся на трубе, —
  не подтверждает;
- исход доставки, адресат и срочность — каждый своим словом; год — только не текущий;
- лежащий агент — те же слова и код, что у соседних команд.

Цена ошибки: `--pending` из трубы или по расписанию «прочитывает» уведомления, которых никто не
видел, — их больше не покажет ни бот, ни терминал; подтверждено больше показанного — пришедшее за
время вывода пропало; `--last N` сводки теряет события на стыке страниц.
"""
from __future__ import annotations

import io
import re
import subprocess
from datetime import timedelta
from typing import Any

import pytest

from awgbot.agent.notify.eventq.model import PAGE, Entry, Waiting
from awgbot.proto import codec
from awgbot.proto import events as ev
from awgbot.proto.errors import RemoteError
from awgbot.util import timeutil
from tests.botscript import flat
from tools import agentcli, events

pytestmark = pytest.mark.unit

AT = "2026-11-12T10:00:00+03:00"


def _e(seq: int, *, state: str = "new", by: str = "", mailed: bool = False, role: str = "admin",
       urgency: str = "normal", text: str = "DUMMY-head\nDUMMY-body", at: str = AT) -> Entry:
    return Entry(seq=seq, at=at, name=ev.evt_backup_missed, role=role, pid=0, urgency=urgency,  # type: ignore[arg-type]
                 state=state, by=by, mailed=mailed, text=text)


def _rows(*rows: Entry) -> Any:
    return codec.encode(list[Entry], list(rows))


def _wait(*rows: Entry, more: int = 0) -> Any:
    return codec.encode(Waiting, Waiting(items=tuple(rows), more=more))


class _Fake:
    """Агент на конце вызывающей стороны: ответы по очереди, что пришло — в `seen`."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.seen: list[tuple[str, dict]] = []

    @property
    def via(self) -> str:
        return "agent"

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        self.seen.append((method, dict(params or {})))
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


class _Closed(_Tty):
    """Терминал, который закрыли посреди вывода."""

    def write(self, s: str) -> int:
        raise BrokenPipeError(32, "DUMMY")


# ── разбор ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("argv, want", [
    ([], events.Want()),
    (["--last", "5"], events.Want(last=5)),
    (["--last=500", "--area", "gateway"], events.Want(last=500, area="gateway")),
    (["--pending"], events.Want(pending=True)),
    (["--pending", "--area=backup"], events.Want(pending=True, area="backup")),
])
def test_the_flags(argv, want):
    assert events.parse(argv) == want


@pytest.mark.parametrize("argv", [["--last", "0"], ["--last", "x"], ["--last"], ["--area", "nosuch"],
                                  ["--pending", "--last", "3"], ["--last", "2", "--last", "3"], ["--all"],
                                  ["--pending=yes"], ["--last", str(events.LAST_MAX + 1)]])
def test_flags_out_of_form_are_a_usage_error_and_the_agent_is_not_called(argv, capsys):
    fake = _Fake()
    assert events.main(argv, caller=_keyed(fake)) == agentcli.RC_USAGE
    assert fake.seen == [] and capsys.readouterr().err.strip()


def test_the_digest_command_is_accepted():
    """Сводка после простоя называет `events --last N` с числом событий в ней."""
    from awgbot.render import digest
    sudo, prog, verb, *argv = digest.LIST_COMMAND.format(n=137).split()
    assert (sudo, prog, verb) == ("sudo", "awg-bot", "events")
    assert events.parse(argv) == events.Want(last=137)


# ── последние ───────────────────────────────────────────────────────────────

def test_the_last_events_are_one_read_and_nothing_is_acknowledged(capsys):
    rows = [_e(1, state="acked", by="telegram"), _e(2)]
    fake = _Fake(_rows(*rows))
    assert events.main([], caller=_keyed(fake)) == agentcli.RC_OK
    assert capsys.readouterr().out.rstrip("\n") == events.last_text(rows, "")
    assert fake.ops == ["notify.eventq.recent"]
    assert {k: fake.seen[0][1][k] for k in ("last", "area")} == {"last": events.LAST, "area": ""}


def test_an_area_goes_to_the_agent_and_an_empty_answer_has_its_own_line(capsys):
    fake = _Fake(_rows())
    assert events.main(["--area", "gateway"], caller=_keyed(fake)) == agentcli.RC_OK
    assert capsys.readouterr().out.rstrip("\n") == events.last_text([], "gateway")
    assert fake.seen[0][1]["area"] == "gateway" and fake.ops == ["notify.eventq.recent"]
    assert events.last_text([], "gateway") != events.last_text([], "")


def test_more_than_a_page_goes_deeper_by_number_and_comes_out_in_order(capsys):
    newest = [_e(s) for s in range(71, 121)]
    middle = [_e(s) for s in range(21, 71)]
    oldest = [_e(s) for s in range(1, 21)]
    fake = _Fake(_rows(*newest), _rows(*middle), _rows(*oldest))
    assert events.main(["--last", "120"], caller=_keyed(fake)) == agentcli.RC_OK
    assert capsys.readouterr().out.rstrip("\n") == events.last_text(oldest + middle + newest, "")
    asked = [(p["last"], p["before"]) for _op, p in fake.seen]
    assert asked == [(PAGE, 0), (PAGE, 71), (20, 21)]


def test_a_short_page_ends_the_walk():
    fake = _Fake(_rows(*[_e(s) for s in range(1, 8)]))
    assert events.collect(agentcli.eventq(_keyed(fake)), 300, "") == [_e(s) for s in range(1, 8)]
    assert len(fake.seen) == 1


def test_a_line_names_the_moment_the_event_the_recipient_the_outcome_and_the_first_line():
    got = events.line(_e(3, state="acked", by="telegram", role="user", urgency="critical"))
    head, first = got.split("\n")
    assert head.startswith(events.when(AT) + " " + ev.evt_backup_missed)
    assert events.URGENCY["critical"] in head and events.ROLE["user"] in head and "telegram" in head
    assert first == events.INDENT + "DUMMY-head" and "DUMMY-body" not in got


def test_every_outcome_has_its_own_words():
    shapes = [dict(state="new"), dict(state="new", mailed=True), dict(state="acked", by="telegram"),
              dict(state="acked", by="cli"), dict(state="failed", by="telegram"), dict(state="expired"),
              dict(state="replaced")]
    words = [events.outcome(_e(1, **kw)) for kw in shapes]
    assert len(set(words)) == len(words)
    assert events.MAILED in words[1] and "cli" in words[3]
    assert all(events.MAILED not in w for i, w in enumerate(words) if i != 1)


def test_normal_urgency_is_not_named():
    assert events.line(_e(1)).split("\n")[0] == f"{events.when(AT)} {ev.evt_backup_missed} → " \
        f"{events.ROLE['admin']}: {events.outcome(_e(1))}"


def test_the_year_is_shown_only_when_it_is_not_this_one():
    now = timeutil.now()
    this = events.when(now.isoformat(timespec="seconds"))
    old = now - timedelta(days=400)
    before = events.when(old.isoformat(timespec="seconds"))
    assert old.strftime(".%y ") in before and now.strftime(".%y ") not in this


# ── ждущие ──────────────────────────────────────────────────────────────────

def test_pending_in_a_terminal_acknowledges_exactly_what_it_showed(capsys):
    rows = [_e(4), _e(9, urgency="critical")]
    w = Waiting(items=tuple(rows), more=0)
    fake = _Fake(_wait(*rows), 2)
    out = _Tty()
    assert events.main(["--pending"], caller=_keyed(fake), out=out) == agentcli.RC_OK
    assert out.getvalue().rstrip("\n") == events.pending_text(w, "", shown=True)
    assert fake.ops == ["notify.eventq.pending", "notify.eventq.ack"]
    assert fake.seen[1][1] == {"seqs": [4, 9]}
    assert capsys.readouterr().err == ""


def test_pending_without_a_terminal_shows_and_acknowledges_nothing(capsys):
    rows = [_e(4)]
    fake = _Fake(_wait(*rows))
    out = io.StringIO()
    assert events.main(["--pending"], caller=_keyed(fake), out=out) == agentcli.RC_OK
    assert out.getvalue().rstrip("\n") == events.pending_text(Waiting(items=tuple(rows), more=0), "", shown=False)
    assert fake.ops == ["notify.eventq.pending"]
    assert capsys.readouterr().err.strip() == events.NOT_SHOWN


def test_a_broken_output_acknowledges_nothing(capsys):
    fake = _Fake(_wait(_e(4)))
    assert events.main(["--pending"], caller=_keyed(fake), out=_Closed()) == agentcli.RC_REFUSED
    assert fake.ops == ["notify.eventq.pending"] and capsys.readouterr().err.strip()


def test_nothing_pending_has_its_own_line_and_no_ack(capsys):
    fake = _Fake(_wait())
    out = _Tty()
    assert events.main(["--pending", "--area", "gateway"], caller=_keyed(fake), out=out) == agentcli.RC_OK
    assert out.getvalue().rstrip("\n") == events.pending_text(Waiting(items=(), more=0), "gateway", shown=True)
    assert fake.ops == ["notify.eventq.pending"] and fake.seen[0][1]["area"] == "gateway"


def test_a_full_page_says_how_many_more_wait():
    rows = tuple(_e(s) for s in range(1, PAGE + 1))
    shown = events.pending_text(Waiting(items=rows, more=3), "", shown=True).split("\n\n")
    quiet = events.pending_text(Waiting(items=rows, more=3), "", shown=False).split("\n\n")
    assert shown[0].endswith(f" {PAGE + 3}") and f"{PAGE}" in shown[-1] and f"{PAGE + 3}" in shown[-1]
    assert len(shown) == PAGE + 2 and quiet[-1] != shown[-1] and quiet[-1] in shown[-1]


def test_a_note_is_the_whole_text_under_its_moment_and_name():
    got = events.note(_e(1, text="DUMMY-head\nDUMMY-body\n\nDUMMY-tail"))
    assert got.split("\n") == [f"{events.when(AT)} {ev.evt_backup_missed} — DUMMY-head",
                               f"{events.INDENT}DUMMY-body", "", f"{events.INDENT}DUMMY-tail"]


def test_a_refused_ack_says_so_after_the_list(capsys, monkeypatch):
    monkeypatch.setattr(agentcli, "where", lambda: "DUMMY-host")
    denied = RemoteError("denied", {"why": "role"}, via="agent")
    fake = _Fake(_wait(_e(4)), denied)
    assert events.main(["--pending"], caller=_keyed(fake), out=_Tty()) == agentcli.RC_REFUSED
    assert capsys.readouterr().err.startswith(agentcli.refusal("notify.eventq.ack", denied, host="DUMMY-host"))


# ── отказы ──────────────────────────────────────────────────────────────────

def test_a_refusal_is_one_line_with_code_one(capsys):
    denied = RemoteError("denied", {"why": "role"}, via="agent")
    assert events.main([], caller=_keyed(_Fake(denied))) == agentcli.RC_REFUSED
    assert capsys.readouterr().err.strip() == agentcli.refusal("notify.eventq.recent", denied,
                                                               host=agentcli.where())


@pytest.mark.parametrize("argv", [[], ["--pending"]])
def test_without_the_agent_the_words_and_code_of_the_neighbours(argv, tmp_path, monkeypatch, capsys):
    real = agentcli.connect
    path = str(tmp_path / "agent.sock")
    monkeypatch.setattr(agentcli, "connect", lambda: real(path))
    assert events.main(argv) == agentcli.RC_ABSENT
    assert capsys.readouterr().err.strip() == agentcli.absent_text(agentcli.Absent(path, missing=True))


# ── awg-bot.sh ──────────────────────────────────────────────────────────────

def _func(text: str, name: str) -> str:
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", text, re.S | re.M)
    if m is None:
        m = re.search(rf"^{re.escape(name)}\(\) *\{{[^\n]*\}}$", text, re.M)
    assert m, f"нет функции {name}()"
    return m.group(0)


@pytest.mark.parametrize("gateway", [False, True])
def test_the_verb_needs_root_and_runs_its_module_on_both_roles(tmp_path, gateway):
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
            + _func(src, "agent_tool") + "\n" + _func(src, "cmd_events") + "\n"
            + 'cmd_events --pending --area "gateway"\n')
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=20, env={"PATH": "/usr/bin:/bin"})
    lines = log.read_text(encoding="utf-8").splitlines()
    assert r.returncode == 4, r.stderr
    assert lines == ["root-checked", f"cwd={inst} argv=-m tools.events --pending --area gateway"], lines
    assert re.search(r"^\s{4}events\)\s+cmd_events \"\$@\" ;;$", src, re.M)


def test_the_help_and_the_header_name_the_verb():
    src = flat()
    assert re.search(r"^  awg-bot events \[--last N\]", _func(src, "usage"), re.M)
    assert re.search(r"^#   events \[--last N\]", src, re.M)
