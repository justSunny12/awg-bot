"""Такты копий модуля агента и их закрытие договором (`monthly`, `event_tick`,
`copy_delivered`, `missed_told`) на стенде модуля: доставка закрывает ровно то, что
закрывал планировщик после доставки, и в том же порядке; отказ чата насовсем
закрывает месяц и отметку, но не отметку события по месячной копии; «сказано» о
пропущенной копии ставится только по `missed_told`; месяц месячной копии до доставки —
память процесса, и доставка любой из копий месяца закрывает свой месяц; гостевой экземпляр отказывает до тел; шлюз без бота назван в факте
ожидания; маркер итога восстановления несёт код причины.

Цена ошибки: доставка, не закрывшая месяц, — копия в чат каждый час; закрывшая отметку
по копии, снятой до события, — свежей копии после события не будет; «сказано» до того,
как сказано, — пропуск копии из-за отказа уведомления молчит весь месяц; память месяца
на диске — после перезапуска доставка закрывает чужой месяц.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from awgbot.agent.backups import _events, _restore
from awgbot.agent.backups import model as bm
from awgbot.proto.errors import ApiError
from tests.backupsstand import Account, Gw, Stand

pytestmark = pytest.mark.unit

PHRASE = "DUMMY-phrase-of-the-copies"


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path)
    yield s
    s.close()


def _why(call) -> dict:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return dict(e.value.data)


def _month_due(st: Stand) -> None:
    st.bk.phrase_set(PHRASE)
    st.bk.month_done("2026-10")


def _event_due(st: Stand) -> str:
    st.bk.phrase_set(PHRASE)
    st.w.gateways[1] = Gw(1, "awglink1", "", "pi")
    st.bk.event_mark("rekey", 1)
    at = json.loads(st.key(_events.EVENT_KEY) or "{}")["at"]
    st.at += timedelta(seconds=st.w.settle)
    return at


def _calls(st: Stand, name: str) -> list[tuple]:
    return [c for c in st.w.calls if c[0] == name]


# ── месячная копия ───────────────────────────────────────────────────────────

def test_a_delivered_monthly_copy_closes_its_month_then_the_event_before_it(st):
    _month_due(st)
    st.bk.event_mark("host")                                     # событие раньше копии
    [fact] = st.bk.monthly(False)
    assert fact.kind == "made" and fact.month == "2026-11" and fact.event_at is None
    assert st.key(_events.MONTH_KEY) == "2026-10" and json.loads(st.key(_events.EVENT_KEY) or "{}").get("at")
    st.bk.copy_delivered(fact.copy.made_at)
    assert st.key(_events.MONTH_KEY) == "2026-11" and st.key(_events.EVENT_KEY) == ""
    assert _calls(st, "event_covered") == [("event_covered", fact.copy.made_at)]
    assert st.bk.live.monthly is None and st.bk.monthly(False) == [], "месяц закрыт — второй копии нет"


def test_a_refused_monthly_copy_closes_the_month_and_not_the_event(st):
    _month_due(st)
    st.bk.event_mark("host")
    [fact] = st.bk.monthly(False)
    st.bk.copy_delivered(fact.copy.made_at, None, True)
    assert st.key(_events.MONTH_KEY) == "2026-11", "отвергнутая копия повторится каждый час"
    assert not _calls(st, "event_covered") and json.loads(st.key(_events.EVENT_KEY) or "{}").get("at")


def test_an_undelivered_monthly_copy_closes_nothing_and_the_retry_makes_a_new_one(st):
    _month_due(st)
    [first] = st.bk.monthly(False)
    st.at += timedelta(hours=1)
    [again] = st.bk.monthly(False)                               # повтор через час: копия снимается заново
    assert again.kind == "made" and again.copy.made_at != first.copy.made_at
    assert st.key(_events.MONTH_KEY) == "2026-10"
    st.bk.copy_delivered(again.copy.made_at)
    assert st.key(_events.MONTH_KEY) == "2026-11"


def test_a_restart_between_the_copy_and_its_delivery_leaves_the_month_open(st, tmp_path):
    """Месяц — в памяти процесса: после перезапуска доставка копии, снятой до него, месяц
    не закрывает (как планировщик, у которого месяц жил в задании), догон снимает заново."""
    _month_due(st)
    [fact] = st.bk.monthly(False)
    again = Stand(tmp_path)                                      # та же база, новая память процесса
    try:
        again.bk.copy_delivered(fact.copy.made_at)
        assert again.key(_events.MONTH_KEY) == "2026-10", "доставка без памяти закрыла месяц"
        [made] = again.bk.monthly(True)
        assert made.kind == "made" and made.month == "2026-11" and _calls(again, "make") == [("make",)]
    finally:
        again.close()


def test_a_copy_not_of_the_month_closes_only_the_event(st):
    """Копия кнопкой (её момент — не момент месячной копии процесса): месяц не трогается."""
    _month_due(st)
    [fact] = st.bk.monthly(False)
    st.bk.event_mark("host")
    st.at += timedelta(minutes=1)
    button = st.bk.make()
    st.bk.copy_delivered(button.made_at)
    assert st.key(_events.MONTH_KEY) == "2026-10" and st.key(_events.EVENT_KEY) == ""
    assert st.bk.live.monthly is not None and st.bk.live.monthly.made_at == fact.copy.made_at


@pytest.mark.parametrize("refused", [False, True])
def test_of_two_copies_of_a_month_the_first_delivered_closes_it(st, refused):
    """Догон на старте и задание по расписанию сняли по копии; первая дошла (или чат
    отверг её насовсем), вторая — нет: месяц закрыт доставкой первой, повтор второй
    третьей копии не снимает."""
    _month_due(st)
    [first] = st.bk.monthly(True)
    st.at += timedelta(seconds=5)
    [second] = st.bk.monthly(False)
    assert first.kind == second.kind == "made" and first.copy.made_at != second.copy.made_at
    st.bk.copy_delivered(first.copy.made_at, None, refused)
    assert st.key(_events.MONTH_KEY) == "2026-11" and st.bk.live.monthly is None
    st.at += timedelta(hours=1)
    assert st.bk.monthly(False) == [] and _calls(st, "make") == [("make",), ("make",)]


def test_the_second_copy_delivered_late_does_not_reopen_its_month(st):
    _month_due(st)
    [first] = st.bk.monthly(False)
    st.at += timedelta(seconds=5)
    [second] = st.bk.monthly(False)
    st.bk.copy_delivered(second.copy.made_at)
    st.bk.copy_delivered(first.copy.made_at)
    assert st.key(_events.MONTH_KEY) == "2026-11" and st.bk.live.months == {}
    assert _calls(st, "event_covered") == [("event_covered", second.copy.made_at),
                                           ("event_covered", first.copy.made_at)]


def test_a_mailed_monthly_copy_needs_no_delivery(st):
    _month_due(st)
    st.w.account, st.w.channel = Account(), "email"
    [fact] = st.bk.monthly(False)
    assert fact == bm.CopyFact(kind="mailed", copy=fact.copy, month="2026-11")
    assert st.key(_events.MONTH_KEY) == "2026-11" and st.bk.live.monthly is None


def test_the_missed_month_is_told_only_by_missed_told(st):
    st.bk.month_done("2026-10")
    first = st.bk.monthly(False)
    assert first == [bm.CopyFact(kind="missed", month="2026-11")] and st.bk.nokey_noticed() == ""
    st.bk.missed_told("2026-11")
    assert st.bk.monthly(False) == [bm.CopyFact(kind="missed", month="2026-11", told=True)]
    st.at += timedelta(days=31)                                  # следующий месяц — снова не сказано
    assert st.bk.monthly(False) == [bm.CopyFact(kind="missed", month="2026-12")]


def test_the_channel_is_asked_by_the_step_the_previous_layer_lets_replace(st):
    """Канал копий — шагом `Hooks.channel` (прежний слой подменяет `backup_channel`):
    почта выбрана, ящика модуль не видит — письмо всё равно уходит портом."""
    _month_due(st)
    st.ports.hooks.channel = lambda: "email"                      # type: ignore[method-assign]
    [fact] = st.bk.monthly(False)
    assert fact.kind == "mailed" and ("mail_copy", fact.copy.names, False) in st.w.calls


# ── копия по событию ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("refused", [False, True])
def test_a_delivered_or_refused_event_copy_closes_its_mark(st, refused):
    at = _event_due(st)
    [fact] = st.bk.event_tick()
    assert fact.kind == "made" and fact.event_at == at
    st.bk.copy_delivered(fact.copy.made_at, fact.event_at, refused)
    assert _calls(st, "event_done") == [("event_done", at)]
    assert st.key(_events.EVENT_KEY) == "" and st.key(_events.EVENT_FILE_KEY) == ""
    assert not _calls(st, "event_covered") and st.bk.event_tick() == []


def test_an_event_after_the_copy_survives_its_delivery(st):
    at = _event_due(st)
    [fact] = st.bk.event_tick()
    st.bk.event_mark("host")                                     # новое событие, пока копия ждала доставки
    st.bk.copy_delivered(fact.copy.made_at, at)
    left = json.loads(st.key(_events.EVENT_KEY) or "{}").get("at")
    assert left and left != at, "новое событие снято чужой доставкой"


def test_an_event_copy_by_mail_is_closed_by_the_tick(st):
    at = _event_due(st)
    st.w.account, st.w.channel = Account(), "email"
    [fact] = st.bk.event_tick()
    assert fact.kind == "mailed" and fact.event_at == at and _calls(st, "event_done") == [("event_done", at)]


def test_the_scheduler_gives_the_caption_the_same_marks_the_copy_was_made_by(st):
    """Подпись копии по событию строит прежний слой по отметке: планировщик собирает её из
    факта — те же причины в том же порядке, у шлюза — имя, подпись и номер (и снятого)."""
    from awgbot.runtime.scheduler import backup as sched
    st.bk.phrase_set(PHRASE)
    st.w.gateways[1] = Gw(1, "awglink1", "DUMMY", "pi")
    st.w.gateways[3] = Gw(3, "awglink3", "", "pi3")
    for kind, slot in (("rekey", 1), ("remove", 3), ("host", None), ("reserve", None)):
        st.bk.event_mark(kind, slot)
    del st.w.gateways[3]
    due = json.loads(st.key(_events.EVENT_KEY) or "{}")
    st.at += timedelta(seconds=st.w.settle)
    [fact] = st.bk.event_tick()
    assert sched._due(fact) == due


def test_an_event_copy_with_no_files_waits_and_does_not_fall(st):
    _event_due(st)
    st.ports.hooks.event_paths = lambda due: []                  # type: ignore[method-assign]
    [fact] = st.bk.event_tick()
    assert fact.kind == "made" and fact.copy.names == [] and fact.copy.made_at


# ── гостевой экземпляр ───────────────────────────────────────────────────────

@pytest.mark.parametrize("op, args", [
    ("monthly", (False,)), ("monthly", (True,)), ("event_tick", ()),
    ("copy_delivered", ("2026-11-11T12:00:00+03:00",)), ("missed_told", ("2026-11",)),
])
def test_the_guest_instance_refuses_the_ticks_before_the_bodies(st, op, args):
    st.bk.month_done("2026-10")
    st.w.guest = True
    assert _why(lambda: getattr(st.bk, op)(*args)) == {"why": bm.GUEST}
    assert st.w.calls == [] and st.key(_events.MONTH_KEY) == "2026-10" and st.bk.nokey_noticed() == ""


# ── ожидание шлюзов: шлюз без бота ───────────────────────────────────────────

def test_a_gateway_without_a_bot_is_named_so_in_the_late_fact(st):
    merge = bm.RestoreMerge(line="same", empty=False, created_at="", lost=[], slots=[
        bm.SlotPlan(slot=1, case="same", name="a"), bm.SlotPlan(slot=2, case="same", name="b")])
    st.w.gateways[1], st.w.gateways[2] = Gw(1, "awglink1", "", "a"), Gw(2, "awglink2", "", "b")
    st.w.no_bots, st.w.bots = {2}, {1: "DUMMY_bot"}
    st.bk.restore_wait_start(merge)
    st.at += timedelta(minutes=st.w.wait_min)
    late = {f.gateway.slot: (f.bot, f.no_bot) for f in st.bk.restore_wait_tick()}
    assert late == {1: ("DUMMY_bot", False), 2: ("", True)}


# ── итог восстановления: код причины ─────────────────────────────────────────

@pytest.mark.parametrize("marker, code", [
    ({"failed": "DUMMY", "code": "merge"}, "merge"),
    ({"failed": "DUMMY"}, ""),                                   # маркер прежнего вида
    ({"failed": "DUMMY", "code": "lunch"}, ""),                  # код не из перечня — нет кода
    ({"failed": "DUMMY", "code": "aborted", "release": "4.9.1", "from": "4.9.0"}, "aborted"),
])
def test_the_restore_marker_gives_its_code_and_the_same_words(st, marker, code):
    (st.root / "data" / _restore.RESTORE_FAILED).write_text(json.dumps(marker), encoding="utf-8")
    got = st.bk.restore_done()
    assert got is not None and got.code == code and got.failed.detail == "DUMMY" and got.done is None


def test_a_done_restore_has_no_code(st):
    (st.root / "data" / _restore.RESTORE_DONE).write_text('{"created_at": "", "source": "DUMMY", "version": ""}',
                                                          encoding="utf-8")
    got = st.bk.restore_done()
    assert got is not None and got.failed is None and got.code == ""
