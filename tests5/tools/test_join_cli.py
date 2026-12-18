"""Подключение шлюза командой с терминала: `tools/join.py` над собранной ролью шлюза и настоящим диспетчером провода
агента классом `cli`; исполнитель `gw.join` подменён сценарием хода, правила доступа — настоящие.

Цена ошибки: ход печатается на каждом опросе — рамка с кодом тонет в повторах; смена кода (шлюз переподключился)
не показана — человек вводит погасший код; итог 0 при отказе сервера — установщик говорит «подключён»;
итог зовёт адаптер Telegram шлюза или предлагает открыть его бота; токен — закрытый ключ линка — в выводе или
в аргументах вызовов, которые пишет журнал;
Ctrl-C снимает подключение или кончается трассировкой; `--going` печатает номер отказанного сопряжения — установщик
молча повторяет мёртвую команду вместо вопроса.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from awgbot.agent import serve
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.gw.join import begin as join_begin
from awgbot.agent.gw.join.model import Progress
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.types import Moment
from tests5.roles._make import Rig, assemble
from tools import agentcli
from awgbot.agent.slots.model import JOIN_TRIES
from tools import join as cli

pytestmark = pytest.mark.unit

SOCK = "/nonexistent/awg-agent/agent.sock"
JID = "0123456789abcdef"
TOKEN = "AWGJ1." + "DUMMY" * 12
CMD = f"curl -fsSL https://example.org/i.sh | sudo bash -s -- --join {TOKEN}"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone(timedelta(hours=3)))
UNTIL = Moment("2026-11-29T13:07:00+03:00")
RULE = cli.RULE
SLOT_NAME = "Office"
BOT_HANDLE = "awg_gw_bot"


def P(phase: str, code: str = "", left: int | None = None, *, why: str = "", refused_why: str = "",
      need: str = "", detail: str = "", jid: str = JID) -> Progress:
    return Progress(phase=phase, code=code, tries_left=left, until=UNTIL, id=jid, why=why,     # type: ignore[arg-type]
                    refused_why=refused_why, need=need, detail=detail)


class Script:
    """Исполнитель `gw.join`: `begin` отвечает первым ходом (или отказом), `progress` — по очереди, последний ход
    повторяется. Разрез связи (`cut`) — на опросе с этим номером агент перестаёт принимать команды. `progress` до
    `begin` — сопряжение, что было до команды (`before`, по умолчанию нет); опросом он не считается."""

    def __init__(self, first: Progress | ApiError, *rest: Progress | None, before: Progress | None = None) -> None:
        self.first = first
        self.rest = list(rest)
        self.before = before
        self.tokens: list[str] = []
        self.polls = 0

    def begin(self, token: str) -> Progress:
        self.tokens.append(token)
        if isinstance(self.first, ApiError):
            raise self.first
        return self.first

    def progress(self) -> Progress | None:
        if not self.tokens:
            return self.before
        self.polls += 1
        if len(self.rest) > 1:
            return self.rest.pop(0)
        return self.rest[0] if self.rest else (self.first if isinstance(self.first, Progress) else None)


class Recorded:
    """Связь, которая пишет каждый кадр (имя операции и аргументы) и рвётся на `cut_at`-м вызове `method`."""

    def __init__(self, inner: InProc, *, cut: str = "", cut_at: int = 0) -> None:
        self._inner = inner
        self.via = inner.via
        self.frames: list[tuple[str, dict[str, Any]]] = []
        self._cut, self._cut_at = cut, cut_at

    def call(self, method: str, params: Any = None, **kw: Any) -> Any:
        self.frames.append((method, dict(params or {})))
        if method == self._cut and sum(1 for m, _ in self.frames if m == method) >= self._cut_at:
            raise RemoteError("unavailable", {"why": "connect"}, via="agent")
        return self._inner.call(method, params, **kw)


@pytest.fixture
def rig(tmp_path, monkeypatch) -> Rig:
    return assemble(tmp_path, monkeypatch, role="gateway")


def _link(rig: Rig, cls: str = "cli") -> InProc:
    found = serve.dispatcher(rig.assembled, idem=DbIdem(rig.kernel),
                             log=ActionLog(rig.kernel, target_of=rig.assembled.guard.target_of))
    client = InProc(found, client=cls, part=cls, via=serve.PART)
    client.hello()
    return client


def _script(rig: Rig, monkeypatch, script: Script) -> Script:
    api = rig.assembled.of("gw.join").api
    monkeypatch.setattr(api, "begin", script.begin)
    monkeypatch.setattr(api, "progress", script.progress)
    return script


def _admin(rig: Rig) -> None:
    rig.assembled.of("identity").api.admin_put([BindingRef(provider="telegram", subject="1", label="", handle="")])


def _named(rig: Rig, monkeypatch, *, slot: str | None = SLOT_NAME, bot: str | None = BOT_HANDLE) -> None:
    """Имя слота для итога и ответ адаптера, если итог ошибочно его запросит; `None` — чтение отказывает."""
    def fail():
        raise ApiError("failed", {"why": "io"})
    chan = rig.assembled.of("gw.channel").api
    real = chan.server
    if slot is None:
        monkeypatch.setattr(chan, "server", fail)
    else:
        monkeypatch.setattr(chan, "server", lambda: dataclasses.replace(real(), slot_name=slot))
    tg = rig.assembled.of("channels.telegram").api
    monkeypatch.setattr(tg, "adapter", fail if bot is None else (lambda: Adapter(on=True, number=7, handle=bot)))


class Run:
    def __init__(self, rc: int, out: str, err: str, link: Recorded, sleeps: int) -> None:
        self.rc, self.out, self.err, self.link, self.sleeps = rc, out, err, link, sleeps

    @property
    def lines(self) -> list[str]:
        return self.out.splitlines()


def _run(rig: Rig, capsys, *argv: str, env: dict[str, str] | None = None, cut: str = "", cut_at: int = 0,
         interrupt_at: int = 0) -> Run:
    link = Recorded(_link(rig), cut=cut, cut_at=cut_at)
    sleeps = [0]

    def sleep(_s: float) -> None:
        sleeps[0] += 1
        if interrupt_at and sleeps[0] >= interrupt_at:
            raise KeyboardInterrupt
        if sleeps[0] > 50:
            raise AssertionError("ход не кончился")
    rc = cli.main(list(argv), caller=agentcli.Keyed(link, SOCK, sleep=lambda _s: None),      # type: ignore[arg-type]
                  env={cli.ENV: CMD} if env is None else env, sleep=sleep, now=lambda: NOW)
    got = capsys.readouterr()
    return Run(rc, got.out, got.err, link, sleeps[0])


def _frames(run: Run) -> int:
    return sum(1 for ln in run.lines if ln == RULE) // 2


# ── ход ─────────────────────────────────────────────────────────────────────

def test_each_change_is_printed_once_and_equal_polls_print_nothing(rig, monkeypatch, capsys):
    _admin(rig)
    _named(rig, monkeypatch)
    s = _script(rig, monkeypatch, Script(P("pairing"), P("pairing"), P("pairing", "1234", 3), P("pairing", "1234", 3),
                                         P("pairing", "1234", 2), P("pairing", "1234", 2), P("accepted"),
                                         P("accepted"), P("linked"), P("linked"), P("done")))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK and not run.err
    assert s.tokens == [CMD]
    assert _frames(run) == 1 and sum("1234" in ln for ln in run.lines) == 1
    assert cli.until_text(UNTIL, NOW) in run.out
    assert sum("2" in ln and ln.startswith("[awg-bot]") and "1234" not in ln for ln in run.lines) == 1
    tail = run.lines[-4:]
    assert len(set(tail)) == 4, "фаза напечатана дважды"
    assert tail[-1] == cli._DONE_NAMED.format(name=SLOT_NAME)
    assert run.lines.count(cli._LINKED) == 1
    assert all(m != "channels.telegram.adapter" for m, _ in run.link.frames)


def _tries(run: Run) -> list[str]:
    """Строки о попытках — по числу в конце строки хода (текст не цитируем)."""
    return [ln.rstrip()[-1] for ln in run.lines if ln.startswith("[awg-bot]") and ln.rstrip()[-1:].isdigit()]


def test_each_wrong_code_is_a_line_with_its_number_even_when_the_frame_had_no_number(rig, monkeypatch, capsys):
    """До первого неверного кода агент числа попыток не знает (`None` в рамке): первое число после неверного —
    уже строка, второе — тоже; верный код строки о попытках не даёт."""
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, Script(P("pairing", "1234"), P("pairing", "1234"), P("pairing", "1234", 2),
                                     P("pairing", "1234", 2), P("pairing", "1234", 1), P("accepted"), P("done")))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK and _frames(run) == 1, run.out
    assert _tries(run) == ["2", "1"], run.lines


def test_a_number_at_the_limit_of_the_request_is_not_a_wrong_code(rig, monkeypatch, capsys):
    """Число, равное пределу заявки, неверного кода не значит: строки нет."""
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, Script(P("pairing", "1234"), P("pairing", "1234", JOIN_TRIES), P("done")))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK and _tries(run) == [], run.lines


def test_a_new_code_is_a_new_frame(rig, monkeypatch, capsys):
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, Script(P("pairing", "1111", 3), P("pairing", "1111", 2), P("pairing", "2222", 3),
                                     P("done")))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK and _frames(run) == 2
    assert run.out.index("1111") < run.out.index("2222")


def test_a_broken_plumbing_is_one_line_and_the_follow_goes_on(rig, monkeypatch, capsys):
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, Script(P("accepted"), P("keyed"), P("keyed", why="plumbing", detail="nft: DUMMY"),
                                     P("keyed", why="plumbing", detail="nft: DUMMY"), P("linked"), P("done")))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK
    assert sum("nft: DUMMY" in ln for ln in run.lines) == 1
    assert "nft: DUMMY" not in run.lines[-1]


def test_each_phase_after_the_code_is_one_line(rig, monkeypatch, capsys):
    """Подтверждён код, приняты постоянные ключи, встала обвязка — по строке на смену; опросы той же фазы молчат."""
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, Script(P("accepted"), P("accepted"), P("keyed"), P("keyed"), P("linked"), P("done")))
    run = _run(rig, capsys)
    phase_lines = [ln for ln in run.lines if ln.startswith("[awg-bot]")]
    assert run.rc == agentcli.RC_OK and len(phase_lines) == len(set(phase_lines)) >= 4, run.lines
    assert phase_lines.count(cli._LINKED) == 1


@pytest.mark.parametrize("slot, bot", [(None, BOT_HANDLE), (SLOT_NAME, None), (None, None), (SLOT_NAME, ""),
                                       (SLOT_NAME, BOT_HANDLE)],
                         ids=["no_slot", "bot_read_failed", "neither", "bot_not_named_yet", "both_named"])
def test_the_result_names_only_the_slot_without_reading_the_adapter(rig, monkeypatch, capsys, slot, bot):
    _admin(rig)
    _named(rig, monkeypatch, slot=slot, bot=bot)
    _script(rig, monkeypatch, Script(P("done")))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK and not run.err
    last = run.lines[-1]
    assert last == (cli._DONE_NAMED.format(name=slot) if slot else cli._DONE)
    assert BOT_HANDLE not in last and "@" not in last
    assert all(m != "channels.telegram.adapter" for m, _ in run.link.frames)


# ── итоговые коды ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("why", ["code", "cancel", "gone", "bad", "sessions", "expired", ""])
def test_a_refusal_of_the_server_is_one_with_its_words(rig, monkeypatch, capsys, why):
    _script(rig, monkeypatch, Script(P("pairing", "1234", 3), P("refused", why="refused", refused_why=why)))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_REFUSED and run.err and "ОШИБКА" in run.err
    if why in cli._WHY:
        assert cli._WHY[why].splitlines()[0] in run.err
    else:
        assert cli._GONE in run.err


def test_the_words_of_a_code_refusal_differ_from_a_cancel_and_from_the_rest(rig, monkeypatch, capsys):
    errs = set()
    for why in ("code", "cancel", "gone"):
        _script(rig, monkeypatch, Script(P("refused", why="refused", refused_why=why)))
        errs.add(_run(rig, capsys).err)
    assert len(errs) == 3


@pytest.mark.parametrize("progress", [P("pairing", "1234", 3, why="expired"), P("pairing", why="version", need="5.0.0")],
                         ids=["expired", "version"])
def test_an_expired_command_or_another_line_ends_the_follow_with_one(rig, monkeypatch, capsys, progress):
    _script(rig, monkeypatch, Script(P("pairing", "1234", 3), progress))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_REFUSED and run.err
    if progress.why == "version":
        assert "5.0.0" in run.err


@pytest.mark.parametrize("err, word", [
    (ApiError("invalid", {"why": "token", "check": "sum"}), cli._DAMAGED),
    (ApiError("failed", {"why": "expired"}), cli._GONE),
    (ApiError("failed", {"why": "version", "need": "5.0.0"}), "5.0.0"),
    (ApiError("failed", {"why": "link", "detail": "first\nwg: DUMMY failed"}), "wg: DUMMY failed"),
    (ApiError("failed", {"why": "other"}), "gw.join.begin"),
], ids=["token", "expired", "version", "link", "other"])
def test_a_refusal_of_begin_is_one_with_its_words_and_nothing_is_followed(rig, monkeypatch, capsys, err, word):
    s = _script(rig, monkeypatch, Script(err))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_REFUSED and word in run.err
    assert s.polls == 0 and run.out == ""


def test_an_absent_agent_on_begin_is_three(rig, monkeypatch, capsys):
    s = _script(rig, monkeypatch, Script(P("pairing")))
    run = _run(rig, capsys, cut="gw.join.begin", cut_at=1)
    assert run.rc == agentcli.RC_ABSENT and run.err and s.tokens == []


def test_an_agent_gone_in_the_middle_of_the_follow_is_three(rig, monkeypatch, capsys):
    _script(rig, monkeypatch, Script(P("pairing"), P("pairing", "1234", 3)))
    run = _run(rig, capsys, cut="gw.join.progress", cut_at=3)
    assert run.rc == agentcli.RC_ABSENT and _frames(run) == 1 and run.err


def test_ctrl_c_is_130_with_a_line_and_the_pairing_is_not_touched(rig, monkeypatch, capsys):
    s = _script(rig, monkeypatch, Script(P("pairing", "1234", 3)))
    run = _run(rig, capsys, interrupt_at=2)
    assert run.rc == cli.RC_INTERRUPTED and run.lines[-1] == cli._INTERRUPTED
    assert "sudo awg-bot status" in run.lines[-1]
    assert [m for m, _ in run.link.frames if m != "gw.join.progress"] == ["gw.join.begin"] and s.tokens == [CMD]


@pytest.mark.parametrize("argv, env", [((), {}), ((), {cli.ENV: "  "}), (("extra",), None),
                                       (("--going", "x"), None), (("--status",), None)],
                         ids=["no_token", "blank_token", "extra_arg", "going_extra", "old_status"])
def test_out_of_form_is_two_and_the_agent_is_not_called(rig, monkeypatch, capsys, argv, env):
    s = _script(rig, monkeypatch, Script(P("pairing")))
    run = _run(rig, capsys, *argv, env=env)
    assert run.rc == agentcli.RC_USAGE and run.err and run.link.frames == [] and s.tokens == []


def test_the_token_is_only_in_the_argument_of_begin(rig, monkeypatch, capsys):
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, Script(P("pairing", "1234", 3), P("accepted"), P("linked"), P("done")))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK
    assert TOKEN not in run.out and TOKEN not in run.err
    carry = [(m, p) for m, p in run.link.frames if TOKEN in repr(p)]
    assert carry == [("gw.join.begin", {"token": CMD})]


def test_the_token_is_not_in_the_words_of_a_refusal(rig, monkeypatch, capsys):
    _script(rig, monkeypatch, Script(ApiError("invalid", {"why": "token", "check": "sum"})))
    run = _run(rig, capsys)
    assert TOKEN not in run.out + run.err


# ── --going ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("phase", sorted(cli.GOING))
def test_going_prints_the_number_for_each_going_phase(rig, monkeypatch, capsys, phase):
    _admin(rig)
    s = _script(rig, monkeypatch, Script(P("pairing"), before=P(phase)))
    run = _run(rig, capsys, "--going", env={})
    assert run.rc == agentcli.RC_OK and run.lines == [JID] and s.tokens == []


@pytest.mark.parametrize("got", [P("refused", why="refused", refused_why="code"), None], ids=["refused", "none"])
def test_going_prints_nothing_for_a_refused_or_missing_pairing(rig, monkeypatch, capsys, got):
    _script(rig, monkeypatch, Script(P("pairing"), before=got))
    run = _run(rig, capsys, "--going", env={})
    assert run.rc == agentcli.RC_OK and run.out == ""


def test_going_without_the_agent_is_three(rig, monkeypatch, capsys):
    _script(rig, monkeypatch, Script(P("pairing")))
    run = _run(rig, capsys, "--going", env={}, cut="gw.join.progress", cut_at=1)
    assert run.rc == agentcli.RC_ABSENT and run.out == ""


def test_the_going_phases_are_those_of_the_agent():
    assert cli.GOING == frozenset(join_begin.GOING)


def test_the_deadline_is_in_the_host_zone_and_another_day_carries_the_date():
    today = cli.until_text(UNTIL, NOW)
    other = cli.until_text(UNTIL, NOW + timedelta(days=2))
    assert today and len(other) > len(today) and today.split()[0] in other
    assert cli.until_text(None, NOW) == "" and cli.until_text(Moment("garbage"), NOW) == ""


# ── права: настоящие правила, без подмены ───────────────────────────────────

def test_before_the_admin_begin_and_progress_are_open_to_the_terminal_and_closed_to_the_chat(rig, monkeypatch):
    s = _script(rig, monkeypatch, Script(P("pairing")))
    assert rig.assembled.of("identity").api.admin() is None
    term = _link(rig, "cli")
    term.call("gw.join.begin", {"token": CMD}, actor=agentcli.ACTOR, idem="k-1")
    term.call("gw.join.progress", {}, actor=agentcli.ACTOR)
    bot = _link(rig, "bot")
    for op, params in (("gw.join.begin", {"token": CMD}), ("gw.join.progress", {})):
        with pytest.raises(RemoteError) as caught:
            bot.call(op, params, actor="telegram:5", idem="k-2")
        assert caught.value.name in ("denied", "unknown_op"), op
    assert s.tokens == [CMD]


def test_after_the_admin_named_by_the_pairing_the_terminal_stays_admin(rig):
    _admin(rig)
    term = _link(rig, "cli")
    for op in ("gw.join.progress", "gw.channel.server", "channels.telegram.adapter", "gw.mon.repair"):
        try:
            term.call(op, {}, actor=agentcli.ACTOR, idem=f"k-{op}")
        except RemoteError as e:                 # служба хоста в сборке не отвечает — это уже не правило доступа
            assert e.name not in ("denied", "unknown_op"), (op, e.data)


# ── повтор той же команды ────────────────────────────────────────────────────

def _done_after(first: Progress, *, before: Progress | None) -> Script:
    return Script(first, P("pairing", "1234", 3), P("accepted"), P("linked"), P("done"), before=before)


def test_a_new_pairing_says_the_link_is_up(rig, monkeypatch, capsys):
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, _done_after(P("pairing"), before=None))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK and run.lines.count(cli._LINK_UP) == 1, run.lines


def test_a_repeat_of_the_same_command_shows_the_follow_without_the_link_line(rig, monkeypatch, capsys):
    """Тот же номер идущего сопряжения до и после `begin` — линк не тронут: строки о нём нет, ход и рамка — есть."""
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, _done_after(P("pairing", "1234", 3), before=P("pairing", "1234", 3)))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK and cli._LINK_UP not in run.lines, run.lines
    assert _frames(run) == 1 and run.lines[-1].startswith("[awg-bot] ✅"), run.lines


@pytest.mark.parametrize("before", [P("pairing", "1234", 3, jid="fedcba9876543210"), P("refused", refused_why="code")],
                         ids=["other-pairing", "refused-same-id"])
def test_a_begin_that_replaced_or_restarted_the_pairing_says_the_link_is_up(rig, monkeypatch, capsys, before):
    _admin(rig)
    _named(rig, monkeypatch)
    _script(rig, monkeypatch, _done_after(P("pairing"), before=before))
    run = _run(rig, capsys)
    assert run.rc == agentcli.RC_OK and run.lines.count(cli._LINK_UP) == 1, run.lines
