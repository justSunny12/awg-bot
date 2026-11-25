"""Лидер кворума гостя: признак «кворум линии включён» в слове хозяина — форма, сбои снятия ограждения, строки
журнала по эпизодам, снимок фактов."""
from __future__ import annotations

import inspect
import logging

import pytest

from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum import lead_fence
from awgbot.agent.reserve.quorum.api import GuestQuorum
from awgbot.agent.reserve.quorum.guest_build import GuestQuo
from awgbot.agent.reserve.quorum.guest_facts import LINE_OFF, GuestReader, GuestSet
from awgbot.agent.reserve.quorum.guest_side import GuestSide
from awgbot.agent.reserve.quorum.model import GuestMembers

from ._make import KEY, LOGGER, MEMBERS, WG, build, codes, make, whole

TQ = "tick:quorum"
NONE = (KEY, Event(WG, GuestMembers(None, (), None, 0)))


def _hold(rig) -> bool:
    fenced = rig.data().fenced
    return fenced is not None and fenced.hold


# ── форма слова ──────────────────────────────────────────────────────────────
def test_a_word_without_a_set_is_no_set_whatever_the_switch(tmp_path, caplog):
    """Цена ошибки: слово без состава с «выключен» снимает ограждение ожидания — гость пишет, не зная линии."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0)
    rig.word(None, active=False)
    assert rig.side.phase() == "waiting" and _hold(rig)
    assert rig.sent[0] == NONE and rig.kinds(KEY).count(WG) == 1 and TQ not in rig.kinds(KEY)
    assert "guest_set_none" in codes(caplog) and "guest_set_off" not in codes(caplog)


def test_a_word_without_a_set_after_the_switched_off_one_takes_the_set_away(tmp_path):
    """Цена ошибки: пропавший состав оставляет в памяти выключенный — либо ставит ограждение второй раз."""
    rig = make(tmp_path, epoch=0).word(active=False)
    roles = list(rig.roles)
    rig.word(None, active=False)
    assert rig.side.st_part() is None and rig.side.phase() == "waiting" and rig.roles == roles


@pytest.mark.parametrize("active", [1, "yes", None], ids=["number", "text", "none"])
def test_a_switch_that_is_not_a_flag_drops_the_word(tmp_path, caplog, active):
    """Цена ошибки: значение не по форме читается как «включён» либо «выключен» — и машина лидера ставится или
    снимается по слову, которого хозяин не говорил."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    st, sent, rules = rig.side.st_part(), len(rig.sent), rig.rules()
    rig.word(port=8791, active=active)
    assert codes(caplog).count("guest_set_bad") == 1
    assert rig.side.st_part() == st and len(rig.sent) == sent and rig.rules() == rules


def test_without_a_line_the_switch_is_not_read(tmp_path, caplog):
    """Цена ошибки: слово «состава нет» с негодным признаком отброшено, и гость отвечает по снятому составу."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    rig.word(None, active=1)
    assert rig.side.st_part() is None
    assert "guest_set_none" in codes(caplog) and "guest_set_bad" not in codes(caplog)


# ── сбои снятия ограждения ───────────────────────────────────────────────────
def test_a_failing_step_is_repeated_by_the_tick_and_named_once_per_episode(tmp_path, caplog):
    """Цена ошибки: сбой шага роняет поток канала, не повторяется — либо каждый такт пишет строку в журнал."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    rig.send_fail.add(TQ)
    rig.word(active=False)
    assert rig.data().fenced is not None and rig.see("a") == [None]
    rig.side.tick()
    rig.side.tick()
    assert codes(caplog).count("guest_off_failed") == 1 and rig.kinds(KEY).count(TQ) == 3
    rig.send_fail.clear()
    rig.side.tick()
    assert rig.rules()[-1] == "T23w" and rig.data().fenced is None
    rig.side.tick()
    assert rig.kinds(KEY).count(TQ) == 4
    rig.word()
    rig.side.tick()
    assert rig.rules()[-1] == "T26"
    rig.send_fail.add(TQ)
    rig.word(active=False)
    assert codes(caplog).count("guest_off_failed") == 2


def test_the_hold_is_ended_by_the_event_first_and_the_step_follows_in_one_tick(tmp_path):
    """Цена ошибки: шаг идёт до события о составе и ничего не снимает — гость под ожиданием на такт дольше, либо
    шаг снимает ограждение ожидания сам."""
    rig = make(tmp_path, epoch=0)
    rig.send_fail.add(WG)
    rig.word(active=False)
    assert _hold(rig) and TQ not in rig.kinds(KEY)
    rig.send_fail.clear()
    rig.side.tick()
    assert rig.rules()[-2:] == ["T36", "T23w"] and rig.data().fenced is None


def test_a_failing_role_writer_rolls_the_lift_back_whole(tmp_path, caplog):
    """Цена ошибки: строка говорит «ограждения нет», а журнал остался огороженным."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    rig.role_fail = True
    rig.word(active=False)
    assert rig.data().fenced is not None and rig.jrn.role == "fenced"
    assert codes(caplog).count("guest_off_failed") == 1
    rig.role_fail = False
    rig.side.tick()
    assert rig.data().fenced is None and rig.roles[-1] == ("holder", "unfence_start")


# ── строки журнала ───────────────────────────────────────────────────────────
def test_the_line_about_the_switched_off_quorum_is_one_per_episode(tmp_path, caplog):
    """Цена ошибки: о выключенном кворуме не сказано вовсе — либо сказано на каждое слово хозяина."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path)
    for _ in range(3):
        rig.word(active=False)
    assert codes(caplog).count("guest_set_off") == 1
    rig.word()
    rig.word(active=False)
    assert codes(caplog).count("guest_set_off") == 2
    rig.word(None)
    rig.word(active=False)
    assert codes(caplog).count("guest_set_off") == 3


def test_the_switched_on_quorum_has_no_such_line(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).word()
    rig.word()
    assert "guest_set_off" not in codes(caplog) and "guest_off_failed" not in codes(caplog)


# ── память и снимок ──────────────────────────────────────────────────────────
def test_a_changed_switched_off_set_is_kept_and_sends_no_step_without_a_fence(tmp_path):
    """Цена ошибки: хозяин после включения видит у гостя прежний состав и порт."""
    rig = make(tmp_path).word(active=False)
    wider = MEMBERS + ("a3",)
    rig.word(members=wider, port=8791, active=False)
    st = rig.side.st_part()
    assert st is not None and (st.members, st.port, st.active) == (wider, 8791, False) and st.why == ()
    rig.word(members=wider, port=8791, active=False)
    assert TQ not in rig.kinds(KEY)


def test_the_snapshot_carries_the_switch_as_a_reason_off(tmp_path):
    """Цена ошибки: сверка не снимает машину при выключенном кворуме — либо снимает при включённом."""
    rig = make(tmp_path)
    reader = GuestReader(rig.engine)
    reader.put(GuestSet("a", MEMBERS, Timing(), False))
    core, facts = reader.core(), reader.facts()
    assert core.off == LINE_OFF and core.paired
    assert facts.off == LINE_OFF and facts.waiting is False
    for got in (GuestSet("a", MEMBERS, Timing(), True), GuestSet("a", MEMBERS, Timing())):
        reader.put(got)
        assert reader.core().off == () and reader.facts().off == ()
    reader.put(None)
    assert reader.core().off == () and reader.facts().off == () and reader.facts().waiting


def test_the_reason_of_the_switch_is_not_a_brief_one():
    """Цена ошибки: правило снятия ограждения считает выключение коротким и держит ограждение."""
    assert LINE_OFF and not {o.code for o in LINE_OFF} & set(lead_fence.BRIEF_OFF)


# ── стык ─────────────────────────────────────────────────────────────────────
def test_the_whole_still_fits_the_contract_and_the_switch_has_no_default(tmp_path):
    """Цена ошибки: вход с умолчанием «включён» — забытый признак оставляет гостя под ограждением."""
    rig = build(tmp_path)
    assert whole(rig.quo) is rig.quo
    for owner in (GuestQuorum, GuestQuo, GuestSide):
        got = inspect.signature(owner.members_in).parameters["active"]
        assert got.default is inspect.Parameter.empty, owner.__name__
