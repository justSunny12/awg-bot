"""Лидер кворума гостя: форма слова хозяина на границах, строки журнала по эпизодам, сбои внутри входов."""
from __future__ import annotations

import logging
from dataclasses import replace

import pytest

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.model import GuestMembers
from awgbot.agent.wire.quorum.words import DEFAULT_PORT

from ._make import KEY, LOGGER, MEMBERS, T, WG, codes, make

NONE = (KEY, Event(WG, GuestMembers(None, (), None, 0)))


def _hold(rig) -> bool:
    fenced = rig.data().fenced
    return fenced is not None and fenced.hold


def _boom(*args, **kw):
    raise RuntimeError("DUMMY")


@pytest.mark.parametrize("port", [1, 65535])
def test_a_port_on_the_edge_of_the_range_is_kept(tmp_path, port):
    """Цена ошибки: крайний разрешённый порт хозяина гость молча меняет на порт по умолчанию — пробы линии идут мимо."""
    rig = make(tmp_path, epoch=0).word(port=port)
    st = rig.side.st_part()
    assert st is not None and st.port == port
    assert rig.sent[0][1].body.port == port


@pytest.mark.parametrize("port", [65536, -1, True, "8790", None], ids=["over", "negative", "bool", "text", "none"])
def test_a_port_that_is_not_a_port_number_is_the_default_one(tmp_path, port):
    """Цена ошибки: в память и в событие автомату попадает порт, которого не бывает."""
    rig = make(tmp_path, epoch=0).word(port=port)
    st = rig.side.st_part()
    assert st is not None and st.port == DEFAULT_PORT
    body = rig.sent[0][1].body
    assert body.port == DEFAULT_PORT and type(body.port) is int


def test_the_event_carries_the_digits_of_the_word(tmp_path):
    """Цена ошибки: автомат получает слово о составе без цифр, которые назвал хозяин."""
    own = replace(T.digits(), down_seconds=20)
    rig = make(tmp_path, epoch=0).word(timing=own)
    assert rig.sent[0] == (KEY, Event(WG, GuestMembers("a", MEMBERS, own, 8790)))


@pytest.mark.parametrize("members, timing", [(None, None), (7, None), (MEMBERS, "x")],
                         ids=["no_members", "not_a_sequence", "digits_not_a_record"])
def test_a_word_out_of_shape_without_a_set_is_dropped(tmp_path, caplog, members, timing):
    """Цена ошибки: слово хозяина не по форме роняет поток канала либо доходит до автомата как слово о составе."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    for _ in range(3):
        rig.side.members_in("a", members, timing, 8790, True)
    assert rig.side.phase() == "waiting" and rig.side.st_part() is None and _hold(rig)
    assert rig.sent == [] and rig.rules() == ["T35"]
    assert codes(caplog).count("guest_set_bad") == 1 and "guest_set_none" not in codes(caplog)


def test_the_lines_about_the_set_are_one_per_episode(tmp_path, caplog):
    """Цена ошибки: о принятом составе не сказано вовсе, либо повторная пропажа состава проходит молча."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    rig.word(None)
    rig.word()
    assert codes(caplog).count("guest_set") == 1, "первый годный состав назван сразу"
    rig.word()
    assert codes(caplog).count("guest_set") == 1
    rig.word(None)
    rig.word(None)
    assert codes(caplog).count("guest_set_none") == 2, "новая пропажа состава — новый эпизод"
    rig.word()
    assert codes(caplog).count("guest_set") == 2


def test_a_failed_event_is_told_again_after_a_success(tmp_path, caplog):
    """Цена ошибки: второй отказ события о составе после удачи в журнал не попадает."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    rig.send_fail.add(WG)
    rig.word()
    rig.side.tick()
    assert codes(caplog).count("guest_word_failed") == 1
    rig.send_fail.clear()
    rig.side.tick()
    assert not _hold(rig)
    rig.send_fail.add(WG)
    rig.word()
    assert codes(caplog).count("guest_word_failed") == 2


def test_a_tick_does_not_repeat_the_event_once_the_hold_is_lifted(tmp_path):
    """Цена ошибки: каждый такт под ограждением без ожидания шлёт автомату слово о составе заново."""
    rig = make(tmp_path, epoch=0).word()
    for _ in range(3):
        rig.shift(5)
        rig.side.tick()
    assert rig.kinds(KEY).count(WG) == 1 and _hold(rig) is False


def test_a_waiting_tick_sends_nothing_and_says_nothing(tmp_path, caplog):
    """Цена ошибки: гость без состава шлёт автомату пустой такт машины либо пишет в журнал отказ на ровном месте."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    for _ in range(2):
        rig.side.tick()
        rig.shift(5)
    assert rig.sent == [] and codes(caplog) == [] and _hold(rig)


def test_a_failed_sync_after_the_word_does_not_break_the_entry(tmp_path, caplog):
    """Цена ошибки: сбой сверки машины на слове хозяина уходит в поток канала, и гость остаётся без состава."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    whole, rig.guest_in = rig.guest_in, None      # снимок фактов гостя не собрать: падает и переход, и сверка
    rig.word()
    assert rig.side.phase() == "voting" and _hold(rig)
    assert codes(caplog).count("guest_word_failed") == 2, "отказ события и отказ сверки"
    rig.guest_in = whole
    rig.side.tick()
    assert not _hold(rig) and rig.rules() == ["T35", "T36"]


def test_a_failed_row_read_does_not_break_the_tick_and_is_told_per_episode(tmp_path, caplog, monkeypatch):
    """Цена ошибки: отказ базы на такте гостя уходит в ядро тактов, либо второй эпизод отказов проходит молча."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    with monkeypatch.context() as m:
        m.setattr(rig.engine, "row", _boom)
        rig.side.tick()
        rig.side.tick()
    assert codes(caplog).count("guest_word_failed") == 1 and codes(caplog).count("guest_lead_failed") == 1
    rig.side.tick()
    with monkeypatch.context() as m:
        m.setattr(rig.engine, "row", _boom)
        rig.side.tick()
    assert codes(caplog).count("guest_lead_failed") == 2, "после удачного такта отказ назван снова"


def test_a_quiet_tick_closes_the_episode_of_the_failed_row_read(tmp_path, caplog, monkeypatch):
    """Цена ошибки: после первого эпизода отказов базы на такте все следующие проходят молча."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()          # ожидание снято: повторять событие такту нечего
    with monkeypatch.context() as m:
        m.setattr(rig.engine, "row", _boom)
        rig.side.tick()
        assert codes(caplog).count("guest_word_failed") == 1
        rig.side.tick()
        rig.side.tick()
    assert codes(caplog).count("guest_word_failed") == 1
    n = rig.kinds(KEY).count(WG)
    rig.side.tick()
    assert rig.kinds(KEY).count(WG) == n, "удачный такт события о составе не повторял"
    with monkeypatch.context() as m:
        m.setattr(rig.engine, "row", _boom)
        rig.side.tick()
        rig.side.tick()
    assert codes(caplog).count("guest_word_failed") == 2
