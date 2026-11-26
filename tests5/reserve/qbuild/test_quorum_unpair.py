"""Удаление пары: записи сторон уходят транзакцией вызывающего, память — прочь, замков входов нет."""
from __future__ import annotations

import threading
from typing import Any

import pytest

from awgbot.agent.reserve.quorum.model import INFO_EVERY_S
from awgbot.agent.traffic.model import Live
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.agent.wire.quorum import words
from awgbot.agent.wire.quorum.words import QView
from tests5.reserve.qbuild import _sides
from tests5.reserve.qbuild._make import PROBES_KEY, QKEYS_KEY, make, watched

FORGET = ["qk.unpaired", "probes.unpaired", "pkeys.unpaired", "gw.forget", "pause.forget", "card.forget",
          "cand.unpaired", "host.forget", "qback.unpaired"]


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def voting(tmp_path: Any) -> Any:
    """Голосование включено, взгляд шлюза 1 запомнен, пауза идёт."""
    b = make(tmp_path).enable().confirm()
    kind: Any = "qview"
    b.q.gw_word(1, Message(kind, words.encode(QView(l="a", g=1, w="see", since="", e=1))))
    b.q.pause(60)
    assert b.raw(QKEYS_KEY) is not None and b.raw(PROBES_KEY) is not None
    assert b.built.gw.all() and b.q.gw_opened(1, "5.0.0")
    return b


def test_a_committed_removal_drops_the_records_and_the_memory(tmp_path, caplog):
    """Цена ошибки: новая пара получает ключ кворума и зонды прежней."""
    b = voting(tmp_path)
    b.base.committed(b.q.unpaired)
    assert b.raw(QKEYS_KEY) is None and b.raw(PROBES_KEY) is None
    assert b.built.gw.all() == {}
    assert b.q.gw_opened(1, "5.0.0") == (), "пауза забыта"


def test_a_rolled_back_removal_keeps_the_records(tmp_path, caplog):
    """Цена ошибки: удаление пары сорвалось, а ключа кворума уже нет — голосование выключено у живой пары."""
    b = voting(tmp_path)
    before = (b.raw(QKEYS_KEY), b.raw(PROBES_KEY))
    b.base.rolled_back(b.q.unpaired)
    assert (b.raw(QKEYS_KEY), b.raw(PROBES_KEY)) == before
    assert b.q.keys() is not None


def test_a_removal_without_records_is_quiet(tmp_path, caplog):
    """Цена ошибки: пару, у которой голосование не включалось, нельзя удалить."""
    b = make(tmp_path)
    b.base.committed(b.q.unpaired)
    assert b.raw(QKEYS_KEY) is None and b.raw(PROBES_KEY) is None


def test_the_removal_forgets_side_by_side_in_order(caplog):
    """Цена ошибки: запись стороны остаётся в базе, а её память уже пуста — или наоборот."""
    w = _sides.make()
    w.q.unpaired(object())
    assert w.names() == FORGET


def test_a_failing_side_stops_the_removal(caplog):
    """Цена ошибки: пара удалена, а запись ключа кворума осталась — отказ стороны проглочен."""
    w = _sides.make()
    w.breaks("qk.unpaired")
    with pytest.raises(RuntimeError):
        w.q.unpaired(object())
    assert w.names() == ["qk.unpaired"], "стороне зондов удаление не идёт"


def test_a_failing_record_leaves_the_memory_untouched(caplog):
    """Цена ошибки: запись ключей её линии не снялась, транзакция откатилась, а память сторон кандидата и взгляды
    шлюзов уже забыты — живая пара без них."""
    w = _sides.make()
    w.breaks("pkeys.unpaired")
    with pytest.raises(RuntimeError):
        w.q.unpaired(object())
    assert w.names() == ["qk.unpaired", "probes.unpaired", "pkeys.unpaired"], "память до отказа записи не тронута"


def test_a_failing_record_keeps_the_gateway_views_and_the_pause(tmp_path, caplog, monkeypatch):
    b = voting(tmp_path)

    def broken() -> None:
        raise RuntimeError("DUMMY")

    monkeypatch.setattr(b.built.pkeys, "unpaired", broken)
    with pytest.raises(RuntimeError):
        b.base.committed(b.q.unpaired)
    assert b.built.gw.all(), "взгляды шлюзов целы"
    assert b.q.gw_opened(1, "5.0.0"), "пауза цела"
    assert b.raw(QKEYS_KEY) is not None and b.raw(PROBES_KEY) is not None, "транзакция откатилась"


def test_the_session_mark_goes_with_the_pair(caplog):
    """Цена ошибки: первой сессии новой пары слова ключей и зондов заново не говорятся."""
    w = _sides.make()
    w.q.tick()
    w.q.unpaired(object())
    w.mark()
    w.q.tick()
    assert w.names("qk.session_new", "probes.session_new") == ["qk.session_new", "probes.session_new"]


def test_the_removal_does_not_wait_for_a_running_tick(tmp_path, caplog):
    """Цена ошибки: удаление пары держит замок записи базы и ждёт такта, который ждёт этого замка, — оба стоят."""
    b = make(tmp_path).leading()
    entered, release = threading.Event(), threading.Event()
    failed: list[BaseException] = []

    def live() -> Live:
        entered.set()
        release.wait(30)
        return Live(online=2, flowing=True)

    def tick() -> None:
        try:
            b.q.tick()
        except BaseException as e:                       # noqa: BLE001 — исход потока сверяет тест
            failed.append(e)

    b.rig.traffic.reset("live").answer_with("live", live)
    b.rig.shift(INFO_EVERY_S)                            # справку ответчика сторона лидера спрашивает не чаще
    worker = threading.Thread(target=tick, daemon=True)
    worker.start()
    try:
        assert entered.wait(30), "такт не дошёл до справки: замок входов стороны лидера не взят"
        b.base.committed(b.q.unpaired)
        assert b.raw(QKEYS_KEY) is None and b.raw(PROBES_KEY) is None
        assert worker.is_alive(), "такт всё это время стоял у соседа"
    finally:
        release.set()
        worker.join(30)
    assert not worker.is_alive() and failed == []


def test_the_tick_after_the_pair_is_gone_is_quiet(tmp_path, caplog):
    """Цена ошибки: после удаления пары такт кворума падает на каждом круге, чтения отдают прежнюю пару."""
    b = voting(tmp_path)
    b.base.committed(b.q.unpaired)
    b.rig.unpair()
    b.q.tick()
    assert b.q.st_part() is None and b.q.mine() is None and b.q.keys() is None
