"""Лидер кворума гостя при выключенном кворуме линии: что остаётся после перезапуска, что возвращает включение,
что несут события автомату и строки журнала, как идут за признаком сокет ответчика и счёт хозяину."""
from __future__ import annotations

import logging

from awgbot.agent.quorum.model import Timing
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.quorum.guest_facts import LINE_OFF, GuestReader, GuestSet
from awgbot.agent.reserve.quorum.model import GuestMembers, QuoTick
from awgbot.agent.reserve.quorum.sock_model import PLAN_S
from awgbot.agent.wire.quorum.addrs import responder_addr

from ._make import FENCED, KEY, LOGGER, MEMBERS, T, TIE, UNFENCED, WG, build, codes, make

TQ = "tick:quorum"
PORT = 8790


def _turn(rig) -> None:
    """Оборот долгой задачи, когда подошёл срок её плана."""
    rig.shift(PLAN_S)
    rig.turn()


def _said(caplog, code: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if code in r.getMessage().split(":")[0].split()]


# ── перезапуск ───────────────────────────────────────────────────────────────
def test_between_a_restart_and_the_word_the_guest_does_not_write(tmp_path):
    """Цена ошибки: перезапущенный гость пишет, не зная, выключен ли ещё кворум линии, — либо после слова хозяина
    остаётся без права записи; повтор слова не должен трогать ни строку, ни журнал."""
    rig = make(tmp_path).lead()
    rig.word(active=False)
    rig.restart()
    fenced = rig.data().fenced
    assert rig.rules()[-1] == "T35" and fenced is not None and fenced.hold and rig.jrn.role == "fenced"
    assert rig.side.phase() == "waiting" and rig.see("a", "a1") == [None, None]
    rig.side.tick()
    assert TQ not in rig.kinds(KEY) and rig.jrn.role == "fenced"
    rig.word(active=False)
    assert rig.rules()[-2:] == ["T36", "T23w"] and rig.roles[-1] == ("holder", "unfence_start")
    assert rig.data().fenced is None and rig.jrn.role == "holder"
    rules, roles, sent = rig.rules(), list(rig.roles), len(rig.sent)
    rig.word(active=False)
    rig.side.tick()
    assert rig.rules() == rules and rig.roles == roles
    assert [e.kind for _m, e in rig.sent[sent:]] == [WG], "повтор слова шлёт автомату не только событие о составе"


def test_the_unarmed_guest_after_a_restart_keeps_the_write_right(tmp_path):
    """Цена ошибки: гость, державший эпоху по решению без большинства, после перезапуска при выключенном кворуме
    теряет право записи, которого кворум у него не отнимал."""
    rig = make(tmp_path).word(active=False)
    rig.restart()
    assert rig.rules() == [] and rig.roles == [] and rig.jrn.role == "holder"
    rig.word(active=False)
    assert rig.rules() == [] and rig.roles == [] and TQ not in rig.kinds(KEY)


def test_after_the_adoption_and_a_restart_the_guest_stays_a_follower(tmp_path):
    """Цена ошибки: уступивший гость после перезапуска шлёт шаг снятия ограждения и возвращает себе запись."""
    rig = make(tmp_path, epoch=0).lead()
    rig.see("a", e=3)
    rig.restart()
    rules = rig.rules()
    rig.word(active=False)
    rig.side.tick()
    assert rig.rules() == rules and TQ not in rig.kinds(KEY)
    assert rig.jrn.role == "following" and rig.jrn.holder == "peer" and rig.see("a") == [None]


# ── включение после выключения ───────────────────────────────────────────────
def test_the_lifted_start_fence_returns_with_the_switch_on(tmp_path):
    """Цена ошибки: гость, с которого ограждение старта снято выключением, после включения пишет без единого
    большинства «да»."""
    rig = make(tmp_path, epoch=0).word()
    rig.word(active=False)
    rig.word()
    rig.side.tick()
    fenced = rig.data().fenced
    assert rig.rules()[-2:] == ["T23w", "T26"] and rig.roles[-1] == ("fenced", "fence_start")
    assert fenced is not None and fenced.start and not fenced.hold and not fenced.told and rig.jrn.role == "fenced"
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.rules()[-1] == "T29b" and rig.roles[-1] == ("holder", "unfence_start")


def test_with_the_webhook_elsewhere_the_switch_on_fences_again_without_the_holder_role(tmp_path):
    """Цена ошибки: включение кворума у гостя, чей адрес приёма не здесь, возвращает журналу роль держателя."""
    rig = make(tmp_path, hook_foreign=True).word(active=False)
    rig.word()
    rig.side.tick()
    fenced = rig.data().fenced
    assert rig.rules() == ["T35", "T36", "T23w", "T26"]
    assert fenced is not None and fenced.start and not fenced.hold
    assert all(role == "fenced" for role, _why in rig.roles) and rig.jrn.role == "fenced"


# ── события автомату ─────────────────────────────────────────────────────────
def test_the_event_about_the_set_carries_the_switch(tmp_path):
    """Цена ошибки: тело события говорит «включён» при выключенном кворуме — правило, читающее тело, ошибётся."""
    rig = make(tmp_path, epoch=0).word(active=False)
    assert rig.sent[0] == (KEY, Event(WG, GuestMembers("a", MEMBERS, None, PORT, False)))
    assert rig.sent[1][1].kind == TQ and len(rig.sent) == 2


def test_the_repeated_event_about_the_set_carries_the_switch(tmp_path):
    """Цена ошибки: повтор недошедшего события несёт «включён», хотя хозяин сказал «выключен»."""
    rig = make(tmp_path, epoch=0)
    rig.send_fail.add(WG)
    rig.word(port=8791, active=False)
    rig.send_fail.clear()
    rig.side.tick()
    bodies = [e.body for _m, e in rig.sent if e.kind == WG]
    assert bodies[-1] == GuestMembers("a", MEMBERS, T.digits(), 8791, False)
    assert rig.kinds(KEY)[-2:] == [WG, TQ] and rig.data().fenced is None


def test_an_empty_set_is_no_set_whatever_the_switch(tmp_path, caplog):
    """Цена ошибки: слово с пустым составом и негодным признаком отброшено — гость отвечает по снятому составу."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    rig.word("a", members=(), active=1)
    assert rig.side.st_part() is None and rig.side.phase() == "waiting"
    assert "guest_set_none" in codes(caplog) and "guest_set_bad" not in codes(caplog)


# ── строки журнала ───────────────────────────────────────────────────────────
def test_a_word_out_of_shape_does_not_close_the_episode_of_the_switched_off_quorum(tmp_path, caplog):
    """Цена ошибки: негодное слово между двумя «выключен» заставляет сказать о выключении второй раз."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).word(active=False)
    rig.word(active="yes")
    rig.word(active=False)
    assert codes(caplog).count("guest_set_off") == 1 and codes(caplog).count("guest_set_bad") == 1
    assert [r.levelno for r in _said(caplog, "guest_set_off")] == [logging.INFO]


def test_the_episode_of_failed_lifts_is_closed_by_the_switch_on(tmp_path, caplog):
    """Цена ошибки: после включения и нового выключения о новом сбое снятия ограждения не сказано."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    rig.send_fail.add(TQ)
    rig.word(active=False)
    rig.side.tick()
    assert codes(caplog).count("guest_off_failed") == 1
    rig.word()
    rig.word(active=False)
    assert codes(caplog).count("guest_off_failed") == 2


def test_the_line_about_a_failed_lift_names_the_type_only(tmp_path, caplog):
    """Цена ошибки: текст исключения базы или писателя роли уходит в журнал."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    rig.send_fail.add(TQ)
    rig.word(active=False)
    said = _said(caplog, "guest_off_failed")
    assert [r.levelno for r in said] == [logging.WARNING]
    assert "RuntimeError" in said[0].getMessage() and "DUMMY" not in said[0].getMessage()


def test_a_failing_read_of_the_row_leaves_the_word_taken_and_the_tick_finishes_it(tmp_path, caplog):
    """Цена ошибки: сбой чтения строки роняет поток канала либо такт — или слово хозяина теряется наполовину."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    real = rig.engine.row

    def broken(*args, **kw):
        raise RuntimeError("DUMMY")

    rig.engine.row = broken
    rig.word(active=False)
    rig.side.tick()
    rig.engine.row = real
    st = rig.side.st_part()
    assert st is not None and st.active is False and rig.data().fenced is not None
    assert TQ not in rig.kinds(KEY) and codes(caplog).count("guest_off_failed") == 1
    rig.side.tick()
    assert rig.rules()[-1] == "T23w" and rig.roles[-1] == ("holder", "unfence_start") and rig.see("a") == [None]


def _break_rows(rig) -> None:
    def broken(*args, **kw):
        raise RuntimeError("DUMMY")
    rig.engine.row = broken


def test_a_failure_right_after_a_lift_is_a_new_episode(tmp_path, caplog):
    """Цена ошибки: удачное снятие ограждения не закрывает эпизод сбоев — о следующем сбое журнал молчит."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    rig.send_fail.add(TQ)
    rig.word(active=False)
    rig.send_fail.clear()
    rig.side.tick()
    assert rig.rules()[-1] == "T23w" and codes(caplog).count("guest_off_failed") == 1
    _break_rows(rig)
    rig.side.tick()
    assert codes(caplog).count("guest_off_failed") == 2


def test_a_failure_after_the_fence_went_away_by_another_way_is_a_new_episode(tmp_path, caplog):
    """Цена ошибки: такт, которому снимать уже нечего, не закрывает эпизод сбоев — о следующем сбое журнал молчит."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).word()
    rig.send_fail.add(TQ)
    rig.word(active=False)
    rig.send_fail.clear()
    rig.engine.send(KEY, Event(TQ, QuoTick("wanted")))
    assert rig.data().fenced is None and codes(caplog).count("guest_off_failed") == 1
    sent = len(rig.sent)
    rig.side.tick()
    assert len(rig.sent) == sent, "такт без ограждения шлёт автомату событие"
    _break_rows(rig)
    rig.side.tick()
    assert codes(caplog).count("guest_off_failed") == 2


# ── код выключения наружу не идёт ────────────────────────────────────────────
def test_the_reason_code_stays_inside(tmp_path, caplog):
    """Цена ошибки: придуманная гостем причина выключения показана людям как сказанная хозяином."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path, epoch=0).lead().lose()
    rig.word(active=False)
    rig.side.tick()
    code = LINE_OFF[0].code
    told = rig.told(FENCED) + rig.told(UNFENCED) + rig.told(TIE)
    st = rig.side.st_part()
    assert st is not None and st.why == () and code not in repr(told) and code not in caplog.text


def test_the_snapshot_of_the_switched_off_quorum_keeps_the_other_facts(tmp_path):
    """Цена ошибки: вместе с причиной выключения меняются факты, по которым судят прочие правила гостя."""
    rig = make(tmp_path)
    reader = GuestReader(rig.engine)
    reader.put(GuestSet("a", MEMBERS, Timing(), False))
    facts = reader.facts()
    assert facts.acked and facts.guest and facts.leader and not facts.paired and facts.side == "a"


# ── сборка целиком: вход, счёт, сокет ────────────────────────────────────────
def test_the_entry_of_the_whole_passes_the_switch(tmp_path):
    """Цена ошибки: общая сборка гостя теряет признак — выключенный кворум у стороны лидера включён."""
    rig = build(tmp_path)
    rig.quo.members_in("a", MEMBERS, None, PORT, False)
    st = rig.quo.side.st_part()
    assert st is not None and st.active is False and rig.quo.side.count() is None
    rig.quo.tick()
    assert rig.counts == []


def test_a_count_changed_over_the_switch_is_told_again(tmp_path):
    """Цена ошибки: хозяин после включения кворума показывает счёт голосов прежней машины."""
    rig = build(tmp_path)
    rig.word()
    rig.see("a", "a1")
    rig.quo.tick()
    assert rig.counts == [(2, 3, 2)]
    rig.word(active=False)
    rig.quo.tick()
    assert rig.counts == [(2, 3, 2)] and rig.side.count() is None
    rig.word()
    rig.quo.tick()
    assert rig.counts == [(2, 3, 2), (0, 3, 2)]


def test_a_probe_on_the_socket_not_yet_closed_or_opened_breaks_nothing(tmp_path, caplog):
    """Цена ошибки: проба, пришедшая между словом хозяина и сроком плана ответчика, получает ответ снятой машины
    либо роняет оборот долгой задачи."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = build(tmp_path)
    rig.word()
    _turn(rig)
    assert rig.opener.calls == [(responder_addr("a", clone=True), PORT)]
    rig.word(active=False)
    rig.probe("a")
    rig.turn()
    assert rig.net.count("dgram.close") == 0, "сокет закрыт раньше срока плана — стенд не о том"
    assert rig.replies() == [] and "resp_probe" not in codes(caplog)
    _turn(rig)
    assert rig.net.count("dgram.close") == 1 and "resp_closed" in codes(caplog)
    rig.word()
    rig.probe("a")
    rig.turn()
    assert rig.replies() == [] and len(rig.opener.calls) == 1
    _turn(rig)
    assert len(rig.opener.calls) == 2
    rig.probe("a1")
    rig.turn()
    replies = rig.replies()
    assert len(replies) == 1 and replies[0][0] is not None
