"""Кандидат линии второй стороны через объект протокола: отказ автомата приёма на событии открытия и перезапуск
посреди решения — что остаётся от решения, точек и слов шлюзам её основы."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.reserve.fsm.views import CandView
from awgbot.agent.wire.pair.words import Ask, AskNo
from awgbot.agent.wire.quorum.words import QTakeOk
from tests5.reserve.qbuild._make import Bench, lines, watched
from tests5.reserve.qbuild.test_server_cand import confirm, decided, share


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def words(b: Bench, kind: str) -> list[tuple[int, int, int | None]]:
    """Слова вида, ушедшие шлюзам её основы по гостевому каналу: (слот, эпоха, номер круга)."""
    return [(slot, int(w.e), getattr(w, "n", None)) for slot, w in b.gw(kind)]


def points(b: Bench) -> tuple[int, ...]:
    return tuple(b.rig.engine.row("quorum_cand").data.points)


def collecting(tmp_path: Any) -> Bench:
    b = decided(tmp_path)
    confirm(b)
    assert b.stage() == "points"
    return b


def test_a_refused_open_event_keeps_the_points_and_drops_the_input(tmp_path, caplog):
    """Цена ошибки: автомат приёма отказал, а вход процесса с точками ключа остаётся лежать — либо точки потеряны,
    и решение больше не соберёт ключ."""
    b = collecting(tmp_path)
    b.in_fail = True
    for slot in (1, 2):
        with pytest.raises(RuntimeError):
            b.q.guest_word_in(slot, share(slot))
    assert b.stage() == "points", "запуск не состоялся: решение собирает точки дальше"
    assert points(b) == (2, 3), "принятые точки остались в строке"
    tried = [oid for oid, _, _ in b.inputs]
    assert len(tried) == 2 and len(set(tried)) == 2, "каждая попытка — под своим номером открытия"
    assert b.drops == tried, "вход каждой несостоявшейся попытки убран"
    assert b.opens == []


def test_the_next_tick_after_a_refused_open_event_launches_once(tmp_path, caplog):
    """Цена ошибки: после отказа автомата приёма открытие больше не запускается до новых точек — пользователи её
    основы остаются без сервера."""
    b = collecting(tmp_path)
    b.in_fail = True
    for slot in (1, 2):
        with pytest.raises(RuntimeError):
            b.q.guest_word_in(slot, share(slot))
    refused = list(b.drops)
    b.in_fail = False
    b.q.tick()
    assert b.stage() == "opened"
    assert len(b.opens) == 1 and b.opens[0].oid == b.inputs[-1][0], "событие — под номером последнего входа"
    assert b.opens[0].oid not in refused, "убранный вход не оживает"
    assert b.drops == refused, "вход запуска не убран"
    b.rig.put("in", state="opening")                     # автомат приёма взял событие открытия и ушёл из покоя
    b.q.tick()
    b.round()
    assert len(b.opens) == 1 and b.stage() == "opened", "следующий такт не запускает открытие второй раз"
    assert lines(caplog, "tick_failed") == []


def test_her_leaders_refusal_of_the_ask_reaches_the_decision(tmp_path, caplog):
    """Цена ошибки: её лидер на связи отказал просьбе «забираю», а решение ждёт его согласия до срока — открытие
    опаздывает либо идёт вопреки занятости её лидера."""
    b = decided(tmp_path)
    b.rig.session.reset("alive").answer("alive", True)  # её лидер на связи по линку: решение сначала просит его
    t = b.rig.engine.view(CandView).taking
    for slot in (1, 2):
        b.q.guest_word_in(slot, QTakeOk(l="b", e=t.e, n=t.n))
    b.round()
    assert b.stage() == "ask" and b.words(Ask), "просьба ушла её лидеру"
    b.q.ask_no(AskNo("busy"))
    t = b.rig.engine.view(CandView).taking
    assert (t.stage, t.busy) == ("ask", 1), "«занят» — решение ждёт и считает отказы"
    b.q.ask_no(AskNo("quorum"))
    assert b.stage() == "points", "«решай кворумом» — к точкам ключа без её согласия"


def test_a_restart_while_confirming_releases_each_gateway_once_and_says_no_take(tmp_path, caplog):
    """Цена ошибки: после перезапуска шлюзы её основы держат эпоху решения, которого машина больше не ведёт, —
    либо получают «забираю» повторно без нового решения."""
    b = decided(tmp_path)
    t = b.rig.engine.view(CandView).taking
    before = words(b, "qtake")
    assert sorted(before) == [(1, t.e, t.n), (2, t.e, t.n)], "до перезапуска — один круг «забираю» каждому шлюзу"
    b.restart()
    assert b.rig.engine.view(CandView).taking == t, "строка решения пережила перезапуск"
    b.q.tick()
    b.round()
    assert b.rig.engine.view(CandView).taking is None, "машина создана заново: сверка снимает решение строки"
    assert words(b, "qtake") == before, "после перезапуска «забираю» не повторён"
    assert sorted(words(b, "qrel")) == [(1, t.e, None), (2, t.e, None)], "каждому шлюзу — один `qrel`"
    b.drive(5)
    assert words(b, "qtake") == before and len(words(b, "qrel")) == 2, "обороты после сверки слов не добавили"


def test_a_restart_after_the_launch_says_no_take_and_no_release(tmp_path, caplog):
    """Цена ошибки: перезапуск посреди открытия снимает решение у шлюзов — они откатывают эпоху, на которой их
    пользователи уже принимаются."""
    b = decided(tmp_path)
    confirm(b)
    for slot in (1, 2):
        b.q.guest_word_in(slot, share(slot))
    assert b.stage() == "opened"
    before = words(b, "qtake")
    b.rig.put("in", state="opening")
    b.restart()
    b.q.tick()
    b.round()
    b.drive(5)
    assert b.stage() == "opened"
    assert words(b, "qtake") == before and len(before) == 2, "«забираю» не повторён"
    assert words(b, "qrel") == [], "решение после запуска не снимается перезапуском"
