"""Итог возврата, срыв приёма, разрыв журнала у базы гостя и сводное по переносу хвоста — событиями
очереди (agent/reserve/move/outbound_return.py: `_return_done`, `_returned_tell`; move/inbound.py:
`_tick_taking`, `_open_gap_tell`; opening/opening.py: `reserve_open_by_points`; journal/tail_notes.py:
`_tail_notes`, `_tail_snap`; journal/ownmove.py: `_own_moved_out`).

- итог возврата несёт числа отчёта слияния полями (профили — из `clients`), трафик моих пользователей
  через резерв за месяц и строки потерь; отчёт прежнего вида (`lost` не список) — без строк;
- итог возврата выпускается раньше сводок хвоста после аварии и отметки С9 — порядок «итог, потом
  сводки» держит номер выпуска в очереди;
- срыв запуска процесса открытия — вариант `launch_failed` с причиной отказа;
- такт, увидевший разрыв журнала у базы гостя и кончившийся срывом приёма, о разрыве молчит (строка
  шла в перечне его действий, а действия такта — срыва), прошедший такт — говорит;
- сводное по переносу хвоста со списком длиннее показанных строк: снимок всего списка пишет место,
  событие несёт его ключ и число записей за строками, ссылку ставит интерфейс; сводка своего переноса,
  выпущенная снова после «адресату не доставить», — тем же снимком; её доставка снимает отметку.

Цена ошибки: итог возврата приходит после сводок переноса (администратор читает подробности раньше
итога) или без чисел; разрыв журнала сказан о приёме, которого уже нет; хвост сводного — текст без
ссылки на весь список, или каждый повтор сводки — новый снимок, вытесняющий прежние из чата.
"""
from __future__ import annotations

import types

import pytest

from awgbot.agent.reserve.journal import ownmove
from awgbot.common import listlink
from awgbot.proto import events as ev
from tests import eventkit, uikit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_vote_common import PEER_ADMIN, box
from tests.integration.test_reserve_emergency_code import CODE, h4
from tests.integration.test_reserve_hosting import _taking, host
from tests.integration.test_reserve_return import _at_step, away

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["away", "box", "h4", "host"]

BOT = "test_bot"


# ── итог возврата ───────────────────────────────────────────────────────────

def test_the_return_report_carries_the_merge_numbers_the_traffic_and_the_lost_lines(away):
    svc = away.svc
    svc.reserve_traffic_out_add(5 * 1024 ** 2, 7 * 1024 ** 2)
    report = {"clients": 2, "devices": 3, "extensions": 4, "blocks": 1, "lost": ["DUMMY-строка <b>1</b>"]}
    _at_step(away, "relay", merge_report=report)
    eventkit.take(svc)
    assert not rm.notices(svc.reserve_wiped_in())
    (returned,) = eventkit.queued(svc, ev.evt_reserveSwitch_returned)
    assert (returned.role, returned.urgency) == ("admin", "normal"), returned
    assert returned.fields == {"peer": "Beta", "profiles": 2, "devices": 3, "extensions": 4, "blocks": 1,
                               "up": 7 * 1024 ** 2, "down": 5 * 1024 ** 2, "lost": ["DUMMY-строка <b>1</b>"]}


def test_a_report_of_the_prior_form_gives_no_lost_lines(away):
    svc = away.svc
    _at_step(away, "relay", merge_report={"lost": True})
    eventkit.take(svc)
    svc.reserve_wiped_in()
    (returned,) = eventkit.queued(svc, ev.evt_reserveSwitch_returned)
    assert returned.fields["lost"] == [] and returned.fields["profiles"] == 0, returned.fields


def test_the_return_report_goes_before_the_tail_and_the_c9_summaries(away):
    svc = away.svc
    _at_step(away, "relay")
    svc.rsv_update("rsv_out", tail_report={"moved": 2, "disputed": [], "total": 0})
    svc.rsv_put("rsv_c9", {"e": 3, "F": 3, "upto": 6, "moved": 1, "disputed": [], "total": 0,
                           "at": "2026-11-10T10:00:00+03:00", "at_ts": 1.0, "k": svc.reserve_k().hex()})
    eventkit.take(svc)
    assert not rm.notices(svc.reserve_wiped_in())
    told = eventkit.queued(svc)
    assert [e.name for e in told] == [ev.name(ev.evt_reserveSwitch_returned),
                                      ev.name(ev.evt_reserveJournal_tail_moved, "crash"),
                                      ev.name(ev.evt_reserveJournal_tail_moved, "c9")], [e.name for e in told]
    assert told[0].seq < told[1].seq < told[2].seq


# ── срыв запуска процесса открытия ──────────────────────────────────────────

def test_a_launch_refused_tells_the_reason_as_launch_failed(h4, monkeypatch):
    def refused(*_a, **_k):
        raise OSError("DUMMY: юнит не запущен")
    monkeypatch.setattr(h4.s, "_rsvopen_launch", refused)
    eventkit.take(h4.s)
    res = h4.s.reserve_code_in(PEER_ADMIN, CODE)
    assert res["why"] == "busy" and not rm.notices(res["actions"]), res
    failed = eventkit.queued(h4.s, ev.evt_reserveSwitch_hosting_failed)
    assert [(e.variant, e.role, e.fields) for e in failed] == [
        ("launch_failed", "admin", {"peer": h4.s.reserve_peer_name(), "reason": "DUMMY: юнит не запущен"})], failed


# ── разрыв журнала у базы гостя ─────────────────────────────────────────────

def test_a_gap_seen_by_a_tick_that_ends_in_a_failure_is_not_told(host):
    svc = host.svc
    _taking(host)
    host.zone.status = {"step": "done", "jgap": "3", "jlost": "1"}
    host.zone.fail_on["serve"] = "порт вебхука занят"
    eventkit.take(svc)
    svc.reserve_in_tick()
    assert svc.reserve_in() == "idle", "условие: такт кончился срывом приёма"
    assert [e.name for e in eventkit.take(svc)] == [ev.name(ev.evt_reserveSwitch_hosting_failed, "aborted")]


def test_a_gap_seen_by_a_passing_tick_is_told_once(host):
    svc = host.svc
    _taking(host)
    host.zone.status = {"step": "done", "jgap": "3", "jlost": "1"}
    eventkit.take(svc)
    svc.reserve_in_tick()
    assert svc.reserve_in() == "taking", "условие: такт прошёл"
    said = eventkit.take(svc)
    assert [(e.name, e.fields) for e in said] == [
        (ev.evt_reserveJournal_open_gap, {"peer": svc.reserve_peer_name(), "gap": 3, "lost": 1})], said
    svc.reserve_in_tick()
    assert not eventkit.queued(svc, ev.evt_reserveJournal_open_gap), "о разрыве сказано второй раз"


# ── сводное: снимок всего списка ────────────────────────────────────────────

def _disputed(n: int) -> list[dict]:
    return [{"kind": "column", "table": "clients", "col": "name", "tail": f"T{i}", "kept": f"H{i}",
             "client_id": None, "name": f"P{i}"} for i in range(n)]


def _snaps(svc) -> int:
    return uikit.count(svc.db, "list_snap:") - uikit.count(svc.db, "list_snap:m:")


@pytest.fixture()
def tail9(mv, monkeypatch):
    rc.pair_row(mv.svc)
    mv.svc.bot_username = BOT
    monkeypatch.setattr(ownmove, "time", types.SimpleNamespace(monotonic=mv.clock.monotonic))
    return mv


def test_the_summary_carries_the_snapshot_key_and_the_rest_and_the_interface_links_it(tail9):
    svc = tail9.svc
    eventkit.take(svc)
    assert svc._tail_notes("crash", 1, _disputed(9), 9) == []
    (e,) = eventkit.queued(svc)
    key = e.fields["snap"]
    assert (e.kind, e.variant, e.fields["more"], len(e.fields["rows"]), e.fields["total"]) == \
        (ev.evt_reserveJournal_tail_replaced, "crash", 4, 5, 9), e.fields
    assert listlink.snap_key(listlink.snap_ref(key)) == key and _snaps(svc) == 1
    (note,) = rm.said_notes(svc)
    assert note.text.split("\n")[-1] == f'… <a href="https://t.me/{BOT}?start=list-snap-{key}">и ещё 4</a>', note.text


def test_without_the_snapshot_the_summary_has_no_key(tail9):
    svc = tail9.svc
    svc.bot_username = ""
    eventkit.take(svc)
    svc._tail_notes("crash", 1, _disputed(9), 9)
    (e,) = eventkit.take(svc)
    assert "snap" not in e.fields and "more" not in e.fields and _snaps(svc) == 0, e.fields


def _own_mark(svc, n: int = 9) -> str:
    mid = "0a1b2c3d"
    svc.rsv_put(ownmove.KEY, {"moves": [{"id": mid, "variant": "self", "range": [], "moved": 1,
                                         "disputed": _disputed(n), "total": n, "lost": n, "fx": True,
                                         "at": "2026-11-10T10:00:00+03:00"}]})
    return mid


def test_an_own_summary_issued_again_keeps_its_snapshot_and_its_delivery_drops_the_mark(tail9):
    svc = tail9.svc
    mid = _own_mark(svc)
    eventkit.take(svc)
    assert svc._own_moved_notes() == []
    (first,) = eventkit.queued(svc)
    assert (first.kind, first.fields["mid"]) == (ev.evt_reserveJournal_tail_replaced, mid), first
    tail9.clock.advance(ownmove.NOTE_RESEND_S + 1)
    assert svc._own_moved_notes() == [] and [e.seq for e in eventkit.queued(svc)] == [first.seq], \
        "ждущая сводка выпущена второй раз"
    assert eventkit.ack(svc, first, "failed_other") and svc.reserve_own_moved_pending()
    tail9.clock.advance(ownmove.NOTE_RESEND_S + 1)
    assert svc._own_moved_notes() == []
    (again,) = eventkit.queued(svc)
    assert again.seq != first.seq and again.fields == first.fields, "повтор — с другим снимком или полями"
    assert _snaps(svc) == 1, "повтор сводки записал второй снимок"
    eventkit.ack(svc, again)
    assert not svc.reserve_own_moved_pending() and not svc.__dict__.get("_gj_snaps"), \
        "доставка не сняла отметку переноса"
