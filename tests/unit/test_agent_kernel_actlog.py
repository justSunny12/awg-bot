"""Ядро агента: журнал действий и чтение пачки под снимком — через настоящий
диспетчер с подставным модулем.

Цена ошибки: действие без строки журнала — «кто это сделал» остаётся без
ответа; аргументы действия в журнале — ключи и пароли в таблице, которая едет
в резервную копию; строки от тактов агента — журнал людей тонет в шуме;
журнал без срока и потолка — база растёт, пока не кончится диск; пачка чтений
вне снимка — карточка с устройством, которого уже нет в списке.
"""
from __future__ import annotations

import ast
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from awgbot.agent.kernel import actlog, tables
from awgbot.agent.kernel.actlog import STORE_TZ, ActionLog, Purged, stamp
from awgbot.agent.kernel.db import COUNTERS, Kernel
from awgbot.agent.kernel.events import LogEmitter
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.dispatch import Call, Dispatcher, Session
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import Meta, Request
from awgbot.proto.idem import Outcome
from awgbot.proto.ops import act, read
from awgbot.proto.types import SHAPES, Moment

pytestmark = pytest.mark.unit

WAIT = 10
ACTOR = "telegram:123"
T0 = datetime(2026, 11, 5, 14, 5, 0, tzinfo=STORE_TZ)


class Clock:
    def __init__(self) -> None:
        self.at = T0

    def __call__(self) -> datetime:
        return self.at


class Things:
    """Подставной модуль: вещи в своей таблице."""

    def __init__(self, kernel: Kernel) -> None:
        self._kernel = kernel
        self.in_read = threading.Event()             # чтение началось
        self.go_on = threading.Event()               # чтению можно продолжать
        self.pause = False

    @act
    def add(self, name: str, secret: str = "") -> int:
        with self._kernel.tx() as cur:
            cur.execute("INSERT INTO things (name) VALUES (?)", (name,))
            return int(cur.lastrowid or 0)

    @act
    def remove(self, id: int) -> bool:
        with self._kernel.tx() as cur:
            cur.execute("DELETE FROM things WHERE id = ?", (id,))
            if cur.rowcount == 0:
                raise ApiError("failed", {"why": "нет", "id": id})
        return True

    @act
    def wait(self) -> int:
        raise ApiError("busy", {"retry": True})

    @act
    def crash(self) -> int:
        raise RuntimeError("сбой с секретом hunter2")

    @read
    def count(self) -> int:
        n = int(self._kernel.conn().execute("SELECT COUNT(*) FROM things").fetchone()[0])
        if self.pause:
            self.in_read.set()
            assert self.go_on.wait(WAIT)
        return n

    @read
    def names(self) -> list[str]:
        return [str(r[0]) for r in self._kernel.conn().execute("SELECT name FROM things ORDER BY id")]


def _target_of(op: str, kwargs) -> str:
    if op == "things.remove":
        return f"thing:{kwargs['id']}"
    return ""


@pytest.fixture
def kernel(tmp_path):
    k = Kernel(tmp_path / "k.db", busy_timeout_ms=2000)
    with k.tx(immediate=True):
        tables.ensure_services(k.conn())
        k.conn().execute("CREATE TABLE things (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL)")
    yield k
    k.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def events():
    return LogEmitter(strict=True)


@pytest.fixture
def journal(kernel, clock, events):
    return ActionLog(kernel, target_of=_target_of, events=events, clock=clock)


@pytest.fixture
def api(kernel):
    return Things(kernel)


@pytest.fixture
def d(kernel, journal, api):
    out = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}),
                     actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)},
                     idem=DbIdem(kernel), on_act=journal.on_act, read_scope=kernel.snapshot)
    out.add("things", api)
    return out


def _do(d, method, params=None, *, actor=ACTOR, client="bot", idem=None, id=1):
    resp, _ = d.handle(Session(client), Request(method, dict(params or {}), Meta(actor, idem), id))
    return resp


def _lines(kernel) -> list[tuple]:
    return [tuple(r) for r in kernel.conn().execute(
        "SELECT actor, op, target, outcome, req, at FROM action_log ORDER BY id")]


def _fill(kernel, n: int, start: datetime, step: timedelta = timedelta(seconds=1)) -> None:
    with kernel.tx() as cur:
        cur.executemany("INSERT INTO action_log (at, actor, op, outcome) VALUES (?, 'cli:root', 'x.y', 'ok')",
                        [(stamp(start + i * step),) for i in range(n)])


# ── запись через диспетчер ───────────────────────────────────────────────────

def test_an_action_leaves_a_line_with_who_what_when_and_how_it_ended(d, kernel):
    resp = _do(d, "things.add", {"name": "телефон"}, id=17)
    assert resp.error is None
    assert _lines(kernel) == [(ACTOR, "things.add", "", "ok", "b17", "2026-11-05T14:05:00+03:00")]


def test_the_moment_of_a_line_is_a_moment_of_the_wire(d, kernel):
    _do(d, "things.add", {"name": "a"})
    at = _lines(kernel)[0][5]
    assert SHAPES[Moment](at) and at.endswith("+03:00")


def test_a_refused_action_leaves_a_line_with_the_code_of_the_refusal(d, kernel):
    assert _do(d, "things.remove", {"id": 40}).error.name == "failed"
    assert _do(d, "things.wait").error.name == "busy"
    assert [(line[1], line[2], line[3]) for line in _lines(kernel)] == [
        ("things.remove", "thing:40", "failed"), ("things.wait", "", "busy")]


def test_the_target_is_named_by_the_function_of_the_assembly(d, kernel):
    made = _do(d, "things.add", {"name": "a"}).result
    assert _do(d, "things.remove", {"id": made}, actor="cli:root", client="cli").error is None
    assert [(line[0], line[1], line[2], line[3]) for line in _lines(kernel)] == [
        (ACTOR, "things.add", "", "ok"), ("cli:root", "things.remove", f"thing:{made}", "ok")]


def test_arguments_of_the_action_never_reach_the_journal(d, kernel):
    _do(d, "things.add", {"name": "телефон", "secret": "hunter2"})
    dump = "\n".join(str(r[0]) for r in kernel.conn().execute("SELECT sql FROM sqlite_master"))
    whole = repr([tuple(r) for r in kernel.conn().execute("SELECT * FROM action_log")])
    assert "hunter2" not in whole and "телефон" not in whole
    assert "action_log" in dump


def test_a_reading_leaves_no_line(d, kernel):
    assert _do(d, "things.count").result == 0
    assert _do(d, "things.names").result == []
    assert _lines(kernel) == []


def test_a_crashed_action_leaves_no_line_and_tells_the_client_nothing(d, kernel):
    """Сбой исполнителя — не исход действия: клиент получает `internal`, в
    журнал исполнителя идёт стек, а строки «кто что сделал» нет — исхода нет."""
    resp = _do(d, "things.crash")
    assert resp.error.name == "internal" and "hunter2" not in repr(resp.error.data)
    assert _lines(kernel) == []


def test_a_repeat_under_a_done_key_leaves_no_second_line(d, kernel):
    for _ in range(3):
        assert _do(d, "things.add", {"name": "a"}, idem="k1").result == 1
    assert len(_lines(kernel)) == 1, "повтор не исполнялся — и в журнале его нет"


def test_the_line_is_a_service_record_not_a_change_of_user_data(d, kernel):
    kinds: list[str] = []
    kernel.on_commit(kinds.append)
    assert _do(d, "things.wait").error.name == "busy"
    assert kinds == [COUNTERS], "строка журнала сама по себе — не повод считать данные изменившимися"


def test_a_failed_target_function_does_not_cost_the_line(kernel, clock, api):
    def broken(op, kwargs):
        raise KeyError("id")
    journal = ActionLog(kernel, target_of=broken, clock=clock)
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), actor_rules={"bot": ("telegram:",)},
                   on_act=journal.on_act)
    d.add("things", api)
    assert _do(d, "things.add", {"name": "a"}).error is None
    assert [(line[1], line[2], line[3]) for line in _lines(kernel)] == [("things.add", "", "ok")]


def test_a_long_target_is_clipped(kernel, clock):
    journal = ActionLog(kernel, target_of=lambda op, kw: "x" * 500, clock=clock)
    journal.on_act(Call(Session("bot"), "things.add", ACTOR, "b1", None), {}, Outcome(result=1))
    assert len(_lines(kernel)[0][2]) == actlog.TARGET_MAX


# ── system:* не пишется ──────────────────────────────────────────────────────

@pytest.mark.parametrize("actor", ["system:traffic", "system:kernel", "system:"])
def test_actions_of_the_agent_itself_are_not_written(journal, kernel, actor):
    journal.on_act(Call(Session("bot"), "traffic.reset", actor, "a1", None), {}, Outcome(result=1))
    journal.write(actor, "traffic.reset")
    assert _lines(kernel) == []


def test_the_wire_cannot_name_a_system_actor_and_leaves_no_line(d, kernel):
    resp = _do(d, "things.add", {"name": "a"}, actor="system:traffic")
    assert resp.error.name == "denied" and _lines(kernel) == []


def test_an_action_without_an_actor_is_not_written(journal, kernel, api):
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), on_act=journal.on_act)
    d.add("things", api)
    assert _do(d, "things.add", {"name": "a"}, actor=None).error is None
    assert _lines(kernel) == []


@pytest.mark.parametrize("actor", ["telegram:123", "cli:root", "apikey:k7f2aa01"])
def test_every_outside_actor_is_written(journal, kernel, actor):
    journal.on_act(Call(Session("bot"), "things.add", actor, "b1", None), {}, Outcome(result=1))
    assert [line[0] for line in _lines(kernel)] == [actor]


@pytest.mark.parametrize("actor", ["guest:rsv", "system:tick", "link:gw1"])
def test_only_people_and_their_clients_are_written(journal, kernel, actor):
    """Гостевой экземпляр второго сервера ведёт свой журнал в своей базе; агент — не человек."""
    journal.on_act(Call(Session("guest"), "things.add", actor, "b1", None), {}, Outcome(result=1))
    journal.write(actor, "things.add")
    assert _lines(kernel) == []


# ── срок ─────────────────────────────────────────────────────────────────────

def test_lines_older_than_the_term_are_removed(journal, kernel, clock):
    _fill(kernel, 5, T0 - timedelta(days=40), timedelta(days=1))       # 40, 39, 38, 37, 36 дней назад
    _fill(kernel, 1, T0 - timedelta(days=38) + timedelta(seconds=1))   # на секунду моложе срока
    _fill(kernel, 4, T0 - timedelta(days=3), timedelta(days=1))
    assert journal.purge(38) == Purged(expired=2, trimmed=0, since=stamp(T0 - timedelta(days=38)))
    assert len(_lines(kernel)) == 8
    assert journal.purge(38) == Purged(expired=0, trimmed=0, since=stamp(T0 - timedelta(days=38)))


def test_the_term_is_removed_in_batches_each_its_own_transaction(journal, kernel, clock):
    _fill(kernel, 11, T0 - timedelta(days=10))
    before = kernel.commits
    assert journal.purge(1, batch=4).expired == 11
    assert kernel.commits - before == 3, "11 строк пачками по 4 — три транзакции"
    assert journal.purge(1) == Purged()


def test_a_purge_with_nothing_to_remove_costs_no_commit(journal, kernel):
    _fill(kernel, 3, T0)
    before = kernel.commits
    assert journal.purge(730).expired == 0
    assert kernel.commits == before


@pytest.mark.parametrize("days", [0, -5])
def test_a_term_shorter_than_a_day_removes_nothing(journal, kernel, days, caplog):
    _fill(kernel, 3, T0 - timedelta(days=900))
    with caplog.at_level("WARNING", logger="awgbot.kernel"):
        assert journal.purge(days).expired == 0
    assert len(_lines(kernel)) == 3 and "не применяется" in caplog.text


def test_the_term_is_a_setting_and_the_template_names_the_default():
    """Срок — настройка: умолчание в шаблоне настроек и в чтении настроек одно."""
    import yaml

    from awgbot.common import config
    root = Path(__file__).resolve().parents[2]
    app = yaml.safe_load((root / "conf" / "app.yaml").read_text(encoding="utf-8"))
    assert app["history"]["action_log_days"] == 730
    source = (root / "awgbot" / "common" / "config.py").read_text(encoding="utf-8")
    assert 'HISTORY_ACTION_LOG_DAYS = _hist.get("action_log_days", 730)' in source
    assert isinstance(config.HISTORY_ACTION_LOG_DAYS, int)


# ── потолок ──────────────────────────────────────────────────────────────────

def test_the_ceiling_is_a_constant_of_the_module():
    """Потолок — константа: ни аргументом конструктора, ни настройкой его не сдвинуть."""
    assert actlog.ACTION_LOG_MAX == 1_000_000 and actlog.TRIM_SHARE == 0.95
    tree = ast.parse(Path(actlog.__file__).read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ActionLog")
    args = {a.arg for fn in cls.body if isinstance(fn, ast.FunctionDef)
            for a in (*fn.args.args, *fn.args.kwonlyargs)}
    assert not {"limit", "max", "ceiling", "maximum"} & args
    assert "config" not in {n.names[0].name.split(".")[-1] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}


def test_at_the_ceiling_the_oldest_are_pushed_out_down_to_the_share(journal, kernel, events, monkeypatch):
    monkeypatch.setattr(actlog, "ACTION_LOG_MAX", 200)
    _fill(kernel, 199, T0 - timedelta(hours=1))
    assert journal.purge(730) == Purged(0, 0, stamp(T0 - timedelta(hours=1))), "до потолка — ничего"
    assert events.seen == ()
    _fill(kernel, 21, T0)                                               # 220 строк при потолке 200
    done = journal.purge(730, batch=7)
    assert done.trimmed == 30 and done.expired == 0                     # до 95 % потолка — 190
    ids = [r[0] for r in kernel.conn().execute("SELECT id FROM action_log ORDER BY id")]
    assert ids == list(range(31, 221)), "ушли самые старые"
    assert done.since == stamp(T0 - timedelta(hours=1) + timedelta(seconds=30))


def test_pushing_out_is_told_by_an_event_and_removal_by_term_is_not(journal, kernel, events, monkeypatch):
    monkeypatch.setattr(actlog, "ACTION_LOG_MAX", 100)
    _fill(kernel, 10, T0 - timedelta(days=800))
    assert journal.purge(730).expired == 10 and events.seen == ()
    _fill(kernel, 100, T0)
    done = journal.purge(730)
    assert done.trimmed == 5
    assert [(e.name, dict(e.fields)) for e in events.seen] == [
        ("evt_service_action_log_trimmed", {"removed": 5, "since": done.since})]
    journal.purge(730)                                                  # ниже потолка — молчит
    assert len(events.seen) == 1


def test_the_term_goes_first_and_the_ceiling_counts_what_is_left(journal, kernel, events, monkeypatch):
    monkeypatch.setattr(actlog, "ACTION_LOG_MAX", 100)
    _fill(kernel, 60, T0 - timedelta(days=800))
    _fill(kernel, 60, T0)
    assert journal.purge(730) == Purged(expired=60, trimmed=0, since=stamp(T0))
    assert events.seen == ()


# ── пачка чтений под снимком ─────────────────────────────────────────────────

def _batch(d, *methods):
    reqs = [Request(m, {}, Meta(ACTOR), i + 1) for i, m in enumerate(methods)]
    return [(r.error, r.result) for r in d.handle_batch(Session("bot"), reqs)]


def _write_between_the_reads(d, kernel, api, *methods):
    """Пачка чтений, посреди которой другой поток добавляет вещь и коммитит."""
    api.pause = True
    out: list = []
    reader = threading.Thread(target=lambda: out.append(_batch(d, *methods)))
    reader.start()
    try:
        assert api.in_read.wait(WAIT)                 # первое чтение пачки сделано
        assert _do(d, "things.add", {"name": "новая"}).error is None
    finally:
        api.go_on.set()
        reader.join(WAIT)
    assert not reader.is_alive()
    return out[0]


def test_a_batch_of_readings_sees_one_base_while_another_thread_writes(d, kernel, api):
    _do(d, "things.add", {"name": "прежняя"})
    count, names = _write_between_the_reads(d, kernel, api, "things.count", "things.names")
    assert count == (None, 1) and names == (None, ["прежняя"]), "список не согласован со счётом"
    api.pause = False
    assert _batch(d, "things.count", "things.names") == [(None, 2), (None, ["прежняя", "новая"])]


def test_without_the_scope_the_same_batch_is_torn(kernel, api):
    """Контроль: тот же сценарий без снимка даёт счёт до записи и список после —
    значит, согласованность выше держит именно снимок."""
    d = Dispatcher(classes=frozenset({"bot"}), primary=frozenset({"bot"}), actor_rules={"bot": ("telegram:",)})
    d.add("things", api)
    _do(d, "things.add", {"name": "прежняя"})
    count, names = _write_between_the_reads(d, kernel, api, "things.count", "things.names")
    assert count == (None, 1) and names == (None, ["прежняя", "новая"])


def test_a_batch_with_an_action_runs_without_the_scope_and_writes_its_line(d, kernel):
    reqs = [Request("things.add", {"name": "a"}, Meta(ACTOR), 1), Request("things.count", {}, Meta(ACTOR), 2)]
    got = [(r.error, r.result) for r in d.handle_batch(Session("bot"), reqs)]
    assert got == [(None, 1), (None, 1)]
    assert [(line[1], line[3]) for line in _lines(kernel)] == [("things.add", "ok")]
