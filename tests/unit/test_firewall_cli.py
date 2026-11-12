"""
Команда `awg-bot firewall …` поверх сокета агента: неинтерактивный мастер,
которым установщик включает фильтр, проверка входа (проба таблицы со сроком),
сообщения о ней в чат — и что без агента.

Команда — клиент модуля файервола агента: базу не открывает, таблицу не
ставит, в Telegram не пишет (сообщения о пробе шлёт процесс службы — исполнитель
договора для терминала на сокете). Агент здесь настоящий: модуль файервола над
базой во временном каталоге за диспетчером сокета, тем же путём провода, что у
живого сокета; служба хоста и Telegram — подставные.

- вывод, коды возврата, сообщения в чат, записи настроек и постановки таблицы —
  те же, что у прежней команды, ходившей в модуль в своём процессе (эталон
  `tests/fixtures/firewall_cli_golden.json` снят с неё на тех же подстановках);
- каждая подкоманда — своими операциями `firewall.*`, от имени терминала, кто под
  sudo — аргументом;
- агента нет — отказ с причиной и кодом 1, ничего не поставлено; перед
  проверкой входа команда агента ждёт (установщик зовёт мастер сразу после
  запуска службы), но не дольше срока; работает без агента только `off` —
  аварийный рычаг, прежним путём;
- принятую таблицу до пробы ставит агент, не команда;
- повтор действия после потерянного ответа — под тем же ключом: одна проба и одно
  сообщение в чате;
- слова отказов службы хоста у команды — те же, что в чате.

Цена ошибки: путь установщика исполняется один раз, на чужом хосте, в момент,
когда человек ограничивает себе SSH; команда, ставящая таблицу мимо агента, —
второй писатель записи пробы; молчащий чат — человек, отрезанный от SSH, не
видит кнопки отката.
"""
from __future__ import annotations

import itertools
import json
import time as _time
import types
from pathlib import Path

import pytest

from awgbot.agent.firewall import api as fw_api
from awgbot.infra import nftguard
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.inproc import InProc
from tests import fwcli_scenarios as sc
from tools import agentcli, firewall as fw, firewall_facts, firewall_trial

pytestmark = pytest.mark.unit

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "firewall_cli_golden.json"
NO_SOCK = "/nonexistent/agent.sock"


class _Core:
    """Таблица файервола со слов службы хоста: идущая проба и её срок, постановки
    принятой. Принятая при идущей пробе снимает пробу — как у службы хоста."""

    def __init__(self, accepted):
        self.left = 0
        self.tries: list = []
        self.applied: list = []
        self.ends = 0
        self.removed = 0
        self.has_accepted = accepted

    def try_apply(self, spec, seconds):
        self.tries.append((spec, seconds))
        if not self.left:
            self.left = int(seconds)

    def try_end(self):
        self.ends += 1
        had, self.left = bool(self.left), 0
        return had

    def apply(self, spec):
        self.applied.append(spec)
        self.left = 0
        self.has_accepted = True

    def remove(self):
        self.removed += 1
        self.left = 0


class _Chat:
    """Bot API со слов `tgsend`: что ушло в чат и что убрано."""

    def __init__(self):
        self.events: list = []
        self.ok = True
        self.next_id = 555

    def post(self, text, buttons=None, chat_id=None):
        if not self.ok:
            self.events.append(["post", text, [list(b) for b in buttons or []], 0])
            return 0
        self.next_id += 1
        self.events.append(["post", text, [list(b) for b in buttons or []], self.next_id])
        return self.next_id

    def send(self, text, buttons=None, chat_id=None):
        self.events.append(["send", text, [list(b) for b in buttons or []]])
        return self.ok

    def retire(self, message_id, chat_id=None):
        self.events.append(["retire", int(message_id)])
        return True


class _Wire:
    """Провод до диспетчера: что команда спрашивала; `down` — сколько первых вызовов
    агент не принимает соединение; `lose` — у какой операции потерять первый ответ."""

    def __init__(self, inner):
        self.inner = inner
        self.seen: list[str] = []
        self.down = 0
        self.lose: str | None = None

    @property
    def via(self):
        return "agent"

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        if self.down:
            self.down -= 1
            raise RemoteError("unavailable", {"op": method, "why": "connect"}, via="agent")
        self.seen.append(method)
        got = self.inner.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)
        if method == self.lose:
            self.lose = None
            raise RemoteError("unavailable", {"op": method, "why": "io"}, via="agent")
        return got


def _world(monkeypatch, tmp_path, start):
    """Настройки — в памяти, база — настоящая во временном каталоге, модуль файервола
    агента — настоящий за диспетчером сокета, служба хоста и Telegram — подставные."""
    from awgbot.agent.firewall.ops import Firewall
    from awgbot.agent.kernel.actor import call_actor
    from awgbot.agent.kernel.clock import Clock
    from awgbot.common import config, settings
    from awgbot.core.fw.model import HostPut, HostState
    from awgbot.domain.services import agentports_firewall
    from awgbot.infra import tgsend
    from awgbot.infra.db import Database
    from awgbot.runtime.fwterm import TerminalFirewall
    from awgbot.util import timeutil
    store = {"app.firewall.enabled": start["enabled"], "app.firewall.ssh_allow": list(start["allow"]),
             "app.firewall.open_tcp": [], "app.firewall.open_udp": [], "app.network.ssh_port": 22}
    monkeypatch.setattr(settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: bool(store.get(k, d)))
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    monkeypatch.setattr(settings, "init", lambda d: None)
    monkeypatch.setattr(config, "ROLE", "main")
    admin = list(start["admin"])
    live = {"set": set(admin)}
    monkeypatch.setattr(nftguard, "enabled", lambda: bool(store["app.firewall.enabled"]))
    monkeypatch.setattr(nftguard, "tunnel_nets", lambda: list(sc.TUNNEL_NETS))
    monkeypatch.setattr(nftguard, "listen_ports", lambda: list(sc.UDP_PORTS))
    monkeypatch.setattr(firewall_facts, "zone_link_ports", lambda: [])
    monkeypatch.setattr(nftguard, "live_set", lambda name: set(live["set"]) if name == nftguard.SET_TUNNEL_ADMIN
                        else pytest.fail(f"набор {name}"))
    monkeypatch.setattr(nftguard, "ufw_active", lambda: False)
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])
    monkeypatch.setattr(nftguard, "_resolve", lambda name: ["192.0.2.250"])
    monkeypatch.setattr(fw, "_ensure_nft", lambda: True)
    core = _Core(start["accepted"])

    def view(spec):
        return [list(spec.ssh_allow4), bool(spec.filter)]

    def host_put(self, spec):
        had = core.left > 0
        if not spec.filter and core.has_accepted:
            core.remove()
        else:
            core.apply(view(spec))
        return HostPut(changed=True, try_ended=had)
    monkeypatch.setattr(agentports_firewall._Core, "host_put", host_put)
    monkeypatch.setattr(agentports_firewall._Core, "host_try", lambda self, spec, s: core.try_apply(view(spec), s))
    monkeypatch.setattr(agentports_firewall._Core, "host_try_end", lambda self: core.try_end())
    monkeypatch.setattr(agentports_firewall._Core, "host_state", lambda self: HostState(
        table=True, accepted=core.has_accepted, in_file=True, nat=True, try_left=core.left))
    monkeypatch.setattr(agentports_firewall._Host, "in_file", lambda self, spec: True)
    monkeypatch.setattr(agentports_firewall._Host, "table", lambda self, spec: "TABLE")
    chat = _Chat()
    for name in ("post", "send", "retire"):
        monkeypatch.setattr(tgsend, name, getattr(chat, name))
    db_path = tmp_path / "bot.db"
    db = Database(str(db_path))
    db.init_schema()
    monkeypatch.setattr(config, "DB_PATH", str(db_path))
    monkeypatch.setenv("SUDO_USER", "admin")
    module = Firewall(db._kernel, clock=Clock(now=lambda: timeutil.now()),
                      ports=agentports_firewall.ports_for(db, admin=lambda: list(admin)), actor=call_actor)
    d = Dispatcher(classes=frozenset({"cli"}), primary=frozenset({"cli"}), actor_rules={"cli": ("cli:root",)})
    d.add("firewall", fw_api.Api, TerminalFirewall(module))
    wire = _Wire(InProc(d, client="cli", part="cli", via="agent"))
    caller = agentcli.Keyed(wire, NO_SOCK, key="cli-t", sleep=lambda s: None)
    # ожидание агента — без настоящих секунд: часы идут скачками
    ticks = itertools.count(0, 5)
    monkeypatch.setattr(firewall_trial, "time", types.SimpleNamespace(monotonic=lambda: float(next(ticks)),
                                                                      sleep=lambda s: None))
    answers: list = []

    def tty(prompt):
        if not answers:
            pytest.fail(f"спросили в неинтерактиве: {prompt}")
        return answers.pop(0)
    monkeypatch.setattr(fw, "_tty_input", tty)
    return types.SimpleNamespace(store=store, core=core, chat=chat, db=db, db_path=db_path, live=live,
                                 answers=answers, wire=wire, caller=caller)


@pytest.fixture()
def world(monkeypatch, tmp_path):
    made: list = []

    def make(**start):
        base = {"enabled": False, "allow": [], "admin": [], "accepted": True}
        where = tmp_path / f"w{len(made)}"
        where.mkdir()
        w = _world(monkeypatch, where, {**base, **start})
        made.append(w)
        return w
    yield make
    for w in made:
        w.db.close()


def _expire(w, *, past: bool):
    """Проба кончилась без команды: у службы хоста её нет; `past` — и срок записи вышел."""
    from awgbot.domain import fwtrial
    from awgbot.infra.db import Database
    w.core.left = 0
    db = Database(str(w.db_path))
    try:
        rec = fwtrial.current(db)
        rec["until"] = _time.time() + (-60 if past else 120)
        db.set_state(fwtrial.KEY, json.dumps(rec))
    finally:
        db.close()


def _refuse(monkeypatch, op):
    from awgbot.agent.firewall.ops import Refused
    from awgbot.domain.services import agentports_firewall

    def boom(self, *a, **k):
        raise Refused("unavailable", "", "", op)
    monkeypatch.setattr(agentports_firewall._Core, op, boom)


def _run(w, argv, capsys) -> tuple[int, str]:
    capsys.readouterr()
    w.chat.events.clear()
    rc = fw.main(list(argv), caller=w.caller)
    return rc, capsys.readouterr().out


def _snapshot(w, argv, rc, out) -> dict:
    return {"argv": list(argv), "rc": rc, "out": out, "chat": list(w.chat.events),
            "store": {k: w.store[k] for k in sorted(w.store)},
            "core": {"tries": [[a, f, s] for (a, f), s in w.core.tries], "applied": [list(x) for x in w.core.applied],
                     "ends": w.core.ends, "removed": w.core.removed, "left": w.core.left}}


# ── то же, что прежняя команда ───────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(sc.SCENARIOS))
def test_the_command_says_and_does_what_it_did_before(name, world, monkeypatch, tmp_path, capsys):
    """Вывод, код возврата, сообщения в чат, настройки и постановки таблицы на каждом
    шаге — как у команды, ходившей в модуль в своём процессе."""
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))[name]
    scen = sc.SCENARIOS[name]
    w = world(**scen["start"])
    got = []
    for step in scen["steps"]:
        if isinstance(step, dict):
            if "expire" in step:
                _expire(w, past=step["expire"])
            elif "chat" in step:
                w.chat.ok = step["chat"]
            elif "refuse" in step:
                _refuse(monkeypatch, step["refuse"])
            elif "live" in step:
                w.live["set"] = set(step["live"])
            elif "answers" in step:
                w.answers[:] = list(step["answers"])
            continue
        rc, out = _run(w, step, capsys)
        got.append(_snapshot(w, step, rc, out))
    assert len(got) == len(golden)
    for mine, theirs in zip(got, golden):
        assert mine == theirs, mine["argv"]


# ── операции агента ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("argv, start, ops", [
    pytest.param(["status"], {}, ["firewall.state"], id="status"),
    pytest.param(["setup", "--allow", "203.0.113.7", "--yes"], {},
                 ["firewall.trial", "firewall.preview", "firewall.state", "firewall.trial_start"], id="setup"),
    pytest.param(["confirm"], {"enabled": True, "allow": [sc.A]},
                 ["firewall.confirm", "firewall.last", "firewall.state", "firewall.state"], id="confirm"),
    pytest.param(["rollback"], {}, ["firewall.rollback"], id="rollback"),
    pytest.param(["off"], {"enabled": True, "allow": [sc.A]}, ["firewall.disable"], id="off"),
    pytest.param(["allow", "198.51.100.9"], {"enabled": True, "allow": [sc.A]}, ["firewall.allow_add"], id="allow"),
    pytest.param(["deny", "198.51.100.9"], {"enabled": True, "allow": [sc.A, sc.B]},
                 ["firewall.trial", "firewall.allow_remove"], id="deny-on"),
    pytest.param(["deny", "198.51.100.9"], {"allow": [sc.A, sc.B]}, ["firewall.allow_remove"], id="deny-off"),
    pytest.param(["apply"], {"enabled": True, "allow": [sc.A]}, ["firewall.sync"], id="apply"),
])
def test_every_subcommand_goes_through_operations_of_the_firewall(argv, start, ops, world, capsys):
    """Команда ничего не ставит и базу не открывает: всё — операциями модуля у агента."""
    w = world(**start)
    _run(w, argv, capsys)
    assert w.wire.seen == ops


def test_who_is_under_sudo_comes_with_the_act(world, monkeypatch, capsys):
    """Через сокет агент видит только root: кто вошёл под sudo, называет аргумент —
    его имя стоит в сообщении о пробе и в записи, кто её снял (не длиннее 32 знаков)."""
    from awgbot.domain import fwtrial
    w = world()
    monkeypatch.setenv("SUDO_USER", "u" * 40)
    _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert fwtrial.current(w.db)["by"] == {"channel": fwtrial.SSH, "user": "u" * 32}
    monkeypatch.delenv("SUDO_USER")
    monkeypatch.setattr(firewall_trial.getpass, "getuser", lambda: "root")
    _run(w, ["rollback"], capsys)
    assert fwtrial.last(w.db)["ended_by"] == {"channel": fwtrial.SSH, "user": "root"}


# ── без агента ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [["status"], ["setup", "--allow", "203.0.113.7", "--yes"], ["confirm"],
                                  ["rollback"], ["allow", "198.51.100.9"], ["deny", "203.0.113.7"], ["apply"]],
                         ids=lambda v: v[0])
def test_without_the_agent_the_command_refuses_and_puts_nothing(argv, world, capsys):
    """Агент не слушает — отказ с причиной и кодом 1. Таблицу «в обход» команда не
    ставит, настроек не пишет, в чат не идёт."""
    w = world(enabled=True, allow=[sc.A, sc.B])
    w.wire.down = 10 ** 6
    before = dict(w.store)
    rc, out = _run(w, argv, capsys)
    absent = agentcli.absent_text(agentcli.Absent(NO_SOCK, missing=True))
    assert rc == 1 and out.rstrip("\n").endswith(absent), out
    assert w.wire.seen == [] and w.chat.events == [] and w.store == before
    assert (w.core.tries, w.core.applied, w.core.ends, w.core.removed) == ([], [], 0, 0)


def test_before_a_check_the_command_waits_for_the_agent_but_not_forever(world, capsys):
    """Установщик зовёт мастер сразу после запуска службы, а сокет агента поднимается в конце
    её старта: команда ждёт — одной строкой, не дольше срока, — и отказывает."""
    w = world()
    w.wire.down = 10 ** 6
    rc, out = _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 1 and out.count(firewall_trial.waiting()) == 1, out
    assert w.wire.down < 10 ** 6 - 2, "агента не ждали"
    assert w.core.tries == [] and w.chat.events == []


def test_the_wait_ends_as_soon_as_the_agent_answers(world, capsys):
    w = world()
    w.wire.down = 3
    rc, out = _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 0 and out.count(firewall_trial.waiting()) == 1, out
    assert len(w.core.tries) == 1 and w.chat.events[0][0] == "post"


def test_without_a_check_the_command_does_not_wait(world, capsys):
    """Ждёт агента только то, что начинает проверку входа (как прежде ждало базу и таблицу)."""
    w = world(allow=[sc.A, sc.B])
    w.wire.down = 10 ** 6
    for argv in (["status"], ["confirm"], ["deny", "198.51.100.9"], ["allow", "192.0.2.1"]):
        rc, out = _run(w, argv, capsys)
        assert rc == 1 and firewall_trial.waiting() not in out, argv


def test_without_the_agent_only_off_works_by_the_lever(world, capsys):
    """Аварийный рычаг: запертый вход чинят выключением фильтра командой root, и служба для
    этого не нужна. Без агента `off` снимает идущую проверку и фильтр сам — тем же выводом,
    теми же сообщениями в чат и записями, что прежняя команда."""
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["off_during_trial"][1]
    w = world()
    _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    w.wire.down = 10 ** 6
    rc, out = _run(w, ["off"], capsys)
    assert _snapshot(w, ["off"], rc, out) == golden
    assert w.wire.seen.count("firewall.disable") == 0


def test_with_the_agent_off_does_not_pull_the_lever(world, monkeypatch, capsys):
    from tools import firewall_lever
    w = world(enabled=True, allow=[sc.A])
    monkeypatch.setattr(firewall_lever, "off", lambda: pytest.fail("рычаг при живом агенте"))
    assert _run(w, ["off"], capsys)[0] == 0 and w.wire.seen == ["firewall.disable"]


def test_off_after_a_lost_answer_does_not_pull_the_lever(world, monkeypatch, capsys):
    """Ответ на выключение потерян, повтор не дошёл — исход неизвестен: команда говорит это,
    а не снимает фильтр второй раз мимо агента."""
    from tools import firewall_lever
    w = world(enabled=True, allow=[sc.A])
    monkeypatch.setattr(firewall_lever, "off", lambda: pytest.fail("рычаг после отправленного действия"))
    w.wire.lose = "firewall.disable"
    real = w.wire.call

    def then_down(method, params=None, **kw):
        if w.wire.seen and w.wire.lose is None:
            w.wire.down = 10 ** 6
        return real(method, params, **kw)
    w.wire.call = then_down
    rc, out = _run(w, ["off"], capsys)
    sent = agentcli.absent_text(agentcli.Absent(NO_SOCK, missing=True, sent=True))
    assert rc == 1 and out.rstrip("\n").endswith(sent), out


# ── агент сам ────────────────────────────────────────────────────────────────

def test_the_accepted_table_before_a_check_is_put_by_the_agent(world, capsys):
    """Принятой таблицы у службы хоста ещё нет (установка) — пробе некуда возвращаться.
    Её ставит агент своей сверкой до пробы; команда не ждёт её и сама не ставит."""
    w = world(accepted=False)
    rc, out = _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 0 and firewall_trial.waiting() not in out
    assert w.core.applied == [[[], False]], "принятая — по настройкам, без пробуемого"
    assert [t[0] for t in w.core.tries] == [[["203.0.113.7/32"], True]], "проба — после принятой"
    assert w.wire.seen == ["firewall.trial", "firewall.preview", "firewall.state", "firewall.trial_start"]


def test_a_repeat_after_a_lost_answer_starts_one_check_and_one_message(world, capsys):
    """Ответ на начало пробы потерян — команда повторяет под тем же ключом: агент отдаёт
    прежний исход, второй пробы и второго сообщения в чате нет."""
    from awgbot.domain import fwtrial
    w = world()
    w.wire.lose = "firewall.trial_start"
    rc, _out = _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 0 and w.wire.seen.count("firewall.trial_start") == 2
    assert len(w.core.tries) == 1 and [e[0] for e in w.chat.events] == ["post"]
    assert fwtrial.current(w.db)["msg"] == w.chat.events[0][3] != 0


# ── слова ────────────────────────────────────────────────────────────────────

_CASES = [("unavailable", ""), ("unavailable", "socket"), ("busy", "executor"), ("invalid", "no_accepted"),
          ("invalid", "range"), ("invalid", "shape"), ("invalid", "unknown"), ("invalid", "other"),
          ("failed", ""), ("failed", "exec"), ("invalid", "argument")]


@pytest.mark.parametrize("op", ["host_put", "host_try", "host_try_end", "host_state", "gate", ""])
@pytest.mark.parametrize("code, why", _CASES)
@pytest.mark.parametrize("detail", ["", "nft: Error: syntax error"])
def test_host_refusals_are_said_as_in_the_chat(op, code, why, detail):
    """Слова отказов по кодам строит команда — своей таблицей; говорят они то же, что чат."""
    from awgbot.domain.services import agentports_firewall
    assert firewall_trial.core_words(op, code, why, detail) == agentports_firewall.words(op, code, why, detail)


@pytest.mark.parametrize("err", [
    RemoteError("unavailable", {"via": "core", "op": "host_try", "code": "unavailable", "why": "", "detail": ""},
                via="agent"),
    RemoteError("failed", {"why": "not_accepted", "op": "host_put", "code": "failed", "host_why": "",
                           "detail": "nft: x"}, via="agent"),
])
def test_a_host_refusal_in_the_agent_answer_is_said_as_in_the_chat(err):
    from awgbot.domain.services import agentports_firewall
    from awgbot.proto.errors import ApiError
    assert firewall_trial.words(err) == str(agentports_firewall.guard_error(ApiError(err.name, err.data)))


@pytest.mark.parametrize("seconds", [1, 21, 22, 25, 30, 59, 60, 61, 90, 120, 180, 300, 660, 900, 1260])
def test_the_term_is_counted_as_in_the_chat(seconds):
    from awgbot.domain.notices import firewall as notes
    assert firewall_trial.span(seconds) == notes.span(seconds)


def test_the_default_term_is_the_agents():
    from awgbot.domain.services import agentports_firewall
    assert firewall_facts.SECONDS == agentports_firewall.conf().trial_seconds


# ── чем команда не ходит ─────────────────────────────────────────────────────

def test_only_the_lever_and_the_facts_reach_past_the_agent():
    """База, слой базы, прежний домен и клиент службы хоста — только у рычага; прежние
    чтения без базы — у `firewall_facts`; команда и её связь с агентом — без них."""
    from tests.archkit import ROOT, imports

    def targets(name):
        return {imp.target for imp in imports(ROOT / "tools" / f"{name}.py", root=ROOT)}

    def past(t):
        return t == "sqlite3" or t.startswith(("awgbot.infra", "awgbot.domain", "awgbot.runtime", "awgbot.bot"))
    for name in ("firewall", "firewall_trial"):
        assert {t for t in targets(name) if past(t)} == set(), name
    facts = {t for t in targets("firewall_facts") if past(t)}
    assert facts <= {"awgbot.infra.nftguard", "awgbot.infra.nftguard.collect"}, facts
    lever = {t for t in targets("firewall_lever") if past(t)}
    assert "awgbot.infra.db" in lever and "awgbot.domain.fwtrial" in lever, lever
