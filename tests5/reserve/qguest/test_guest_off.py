"""Лидер кворума гостя: хозяин сказал «кворум линии выключен» — на каждом состоянии гостя, и что будет, когда кворум
включат снова.

Цена ошибки: гость, уже получавший большинство, после перезапуска стоит под ограждением и ждёт голосов, которых при
выключенном кворуме не будет, — без права записи, пока кворум не включат.
"""
from __future__ import annotations

import logging

from awgbot.agent.reserve.quorum.sock_model import PLAN_S
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.addrs import responder_addr

from ._make import FENCED, KEY, LOGGER, MEMBERS, T, UNFENCED, WG, build, codes, make

TQ = "tick:quorum"
PORT = 8790


def _turn(rig) -> None:
    """Оборот долгой задачи, когда подошёл срок её плана: состав оборот перечитывает не каждый раз."""
    rig.shift(PLAN_S)
    rig.turn()


def test_the_armed_guest_after_a_restart_writes_again_and_is_fenced_anew_when_switched_on(tmp_path):
    """Цена ошибки: перезапущенный гость при выключенном кворуме линии остаётся без права записи."""
    rig = make(tmp_path).lead()
    rig.restart()
    rig.word(active=False)
    assert rig.rules()[-2:] == ["T36", "T23w"] and rig.roles[-1] == ("holder", "unfence_start")
    assert rig.data().fenced is None and rig.jrn.role == "holder"
    assert rig.kinds(KEY)[-2:] == [WG, TQ]
    assert rig.see("a", "a1") == [None, None]
    assert rig.side.phase() == "voting"
    assert rig.side.st_part() == StQuo(l="a", g=1, members=MEMBERS, active=False, why=(), port=PORT, tm=T.digits())
    rig.word()
    rig.side.tick()
    fenced = rig.data().fenced
    assert rig.rules()[-1] == "T26" and rig.roles[-1] == ("fenced", "fence_start")
    assert fenced is not None and fenced.start and not fenced.hold and rig.side.st_part().active
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.rules()[-1] == "T29b" and rig.roles[-1] == ("holder", "unfence_start")


def test_the_start_under_the_hold_ends_with_the_write_right(tmp_path):
    """Цена ошибки: гость со старта ждёт голосов выключенного кворума и не пишет."""
    rig = make(tmp_path, epoch=0).word(active=False)
    assert rig.rules() == ["T35", "T36", "T23w"] and rig.jrn.role == "holder"
    assert rig.data().fenced is None


def test_the_unarmed_guest_is_left_as_it_was(tmp_path):
    """Цена ошибки: выключение кворума трогает строку или журнал гостя, у которого ограждения не было."""
    rig = make(tmp_path).word()
    rig.side.tick()
    rig.word(active=False)
    assert rig.rules() == [] and rig.roles == [] and TQ not in rig.kinds(KEY)
    assert rig.see("a") == [None] and rig.jrn.role == "holder"
    rig.side.tick()
    assert rig.rules() == [] and rig.roles == []
    rig.word()
    rig.see("a", "a1")
    rig.side.tick()
    assert rig.data().armed and rig.roles == []


def test_the_armed_writing_guest_keeps_writing_without_votes(tmp_path):
    """Цена ошибки: при выключенном кворуме срок лишения всё равно истекает, и гость теряет запись."""
    rig = make(tmp_path).lead()
    rig.word(active=False)
    assert rig.roles == [] and TQ not in rig.kinds(KEY) and rig.side.wait_s() is None
    rig.shift(T.yes_window_s + T.down_s + 5)
    rig.side.due()
    rig.side.tick()
    assert rig.data().fenced is None and rig.roles == [] and rig.jrn.role == "holder"
    rig.word()
    rig.side.tick()
    assert rig.rules()[-1] == "T26"


def test_the_told_fence_is_lifted_without_the_event_of_the_return(tmp_path):
    """Цена ошибки: о возврате кворума сказано, хотя голосов не было, — либо ограждение лишения остаётся навсегда."""
    rig = make(tmp_path, epoch=0).lead().lose()
    rig.word(active=False)
    assert rig.rules()[-1] == "T23w" and rig.roles[-1] == ("holder", "unfence_quorum")
    assert rig.told(UNFENCED) == [] and len(rig.told(FENCED)) == 1
    rig.word()
    rig.side.tick()
    fenced = rig.data().fenced
    assert fenced is not None and not fenced.told and fenced.start


def test_the_start_fence_without_the_hold_is_lifted(tmp_path):
    """Цена ошибки: гость, получивший состав до выключения кворума, ждёт первого большинства без срока."""
    rig = make(tmp_path, epoch=0).word()
    rig.word(active=False)
    assert rig.rules()[-1] == "T23w" and rig.roles[-1] == ("holder", "unfence_start")
    assert rig.data().fenced is None


def test_with_the_webhook_elsewhere_the_row_is_cleared_and_the_journal_is_not_touched(tmp_path):
    """Цена ошибки: кворум снимает с журнала ограждение, поставленное не им."""
    rig = make(tmp_path, hook_foreign=True).word(active=False)
    assert rig.rules() == ["T35", "T36", "T23w"] and rig.roles == [("fenced", "fence_start")]
    assert rig.data().fenced is None and rig.jrn.role == "fenced"
    sent = rig.kinds(KEY).count(TQ)
    rig.side.tick()
    assert rig.kinds(KEY).count(TQ) == sent


def test_after_the_adoption_nothing_is_lifted(tmp_path):
    """Цена ошибки: уступивший гость при выключенном кворуме возвращает себе право записи."""
    rig = make(tmp_path, epoch=0).lead()
    rig.see("a", e=3)
    roles, rules = list(rig.roles), rig.rules()
    rig.word(active=False)
    assert rig.roles == roles and rig.rules() == rules and rig.jrn.holder == "peer"
    assert TQ not in rig.kinds(KEY) and rig.see("a") == [None]
    rig.word()
    assert [r.r for r in rig.see("a", "a1") if r is not None] == ["fenced", "fenced"]


def test_after_the_adoption_and_a_restart_no_role_is_written(tmp_path):
    """Цена ошибки: перезапуск уступившего гостя при выключенном кворуме пишет журналу роль держателя."""
    rig = make(tmp_path, epoch=0).lead()
    rig.see("a", e=3)
    rig.restart()
    roles = list(rig.roles)
    rig.word(active=False)
    assert rig.roles == roles and rig.jrn.holder == "peer"


def test_a_probe_of_a_greater_epoch_gets_no_answer_and_moves_nothing(tmp_path):
    """Цена ошибки: гость без машины лидера принимает чужую эпоху по пробе, на которую не отвечает."""
    rig = make(tmp_path, epoch=0).lead()
    rig.word(active=False)
    assert rig.see("a", e=3) == [None]
    assert rig.yields == [] and rig.jrn.epoch == 0 and rig.jrn.holder == "self"


def test_the_responder_and_the_count_follow_the_switch(tmp_path, caplog):
    """Цена ошибки: гость держит сокет ответчика выключенного кворума и шлёт хозяину счёт, которого нет."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = build(tmp_path)
    _turn(rig)
    assert rig.opener.calls == []
    rig.word(active=False)
    _turn(rig)
    assert rig.opener.calls == [] and rig.side.count() is None
    rig.quo.tick()
    assert rig.counts == []
    rig.word()
    _turn(rig)
    assert rig.opener.calls == [(responder_addr("a", clone=True), PORT)]
    rig.quo.tick()
    assert rig.counts == [(0, 3, 2)]
    rig.word(active=False)
    _turn(rig)
    assert "resp_closed" in codes(caplog) and rig.net.count("dgram.close") >= 1
    rig.quo.tick()
    assert rig.side.count() is None and rig.counts == [(0, 3, 2)]
    rig.word()
    rig.quo.tick()
    assert rig.side.count() == (0, 3, 2) and rig.counts == [(0, 3, 2)], "тот же счёт сказан хозяину вторично"
    _turn(rig)
    assert rig.opener.calls == [(responder_addr("a", clone=True), PORT)] * 2, "включённый снова кворум без ответчика"
