"""Приглашение сменить ключи линка (`link_next`), вопрос человеку и его ответ, отзыв сервером, срок вопроса.

Цена ошибки: живой линк тронут до согласия человека — шлюз без связи; человека спрашивают второй раз о том же
переходе после разрыва сессии; отказ забыт, и сервер, повторив тот же номер, снова получает вопрос; ключи с другим
адресом /30 или с ключом вне белого списка (`PostUp` от root) приняты; приглашение, которое сервер отозвал или
заменил, висит с живыми кнопками.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.ask.model import LinkQ
from awgbot.agent.gw.rekey import model as rekey_model
from awgbot.proto.errors import ApiError

from ._make import (FP_NEW, K_NEW, K_NEW2, K_OLD, NEW2, RID, RID2, RID3, SRV_NEW, SRV_NEW2, SRV_OLD,
                    STANDING, SUPERSEDED, WITHDRAWN, asked_and_ready, conf, fps, next_word, server_word, switched, wg)


def test_new_keys_are_asked_about_and_the_live_link_stays_untouched(w):
    w.p.word("link_next", next_word())
    assert w.scene.acks() == [(RID, "asked", "")], "серверу не ушло «спросил человека»"
    assert w.scene.asked() == ["link"], "вопрос раздела link не поднят в gw.ask"
    assert w.scene.switches == [], "живой линк переставлен до согласия человека"
    rk = w.p.api.state()
    assert (rk.phase, rk.auto, rk.since) == ("asked", "", w.st.clock.moment())
    assert rk.key_print in fps(K_NEW, SRV_NEW)
    assert w.p.api.busy() is False, "вопрос — ещё не переключение: обновляться можно"
    q = w.p.question()
    assert q is not None and isinstance(q.link, LinkQ) and q.link.key_print == rk.key_print


def test_the_endpoint_allowed_ips_and_keepalive_of_the_invitation_do_not_matter(w):
    """Документ мог сменить их, пока шлюз был не на связи: отказ из-за них не дал бы сменить ключи никогда."""
    w.p.word("link_next", next_word(text=conf(K_NEW, SRV_NEW, wg(0x23), endpoint="vpn3.example.org:51999",
                                              allowed="10.99.0.1/32, 192.168.70.0/24", keepalive="25-35")))
    assert w.scene.acks() == [(RID, "asked", "")]


def test_the_same_change_again_is_not_asked_twice_and_the_answer_survives(w):
    """Сессия упала между «спросил» и «готов», сервер повторил тот же номер: второго вопроса нет, серверу — своё
    состояние; после «Применить» повтор не откатывает согласие."""
    w.p.word("link_next", next_word())
    w.p.word("link_next", next_word())
    assert w.scene.acks() == [(RID, "asked", ""), (RID, "asked", "")]
    assert w.scene.asked() == ["link"], "тот же переход спрошен второй раз"
    w.p.answer(True)
    w.p.word("link_next", next_word())
    assert w.scene.acks()[-1] == (RID, "ready", "")
    assert w.p.api.state().phase == "ready", "повтор приглашения откатил согласие человека"
    assert w.scene.asked() == ["link"]


def test_a_newer_invitation_supersedes_the_hanging_one_once(w):
    w.p.word("link_next", next_word())
    w.p.word("link_next", next_word(RID2, NEW2))
    assert [e.kind for e in w.st.events.emitted] == [SUPERSEDED], "прежнее приглашение не помечено заменённым"
    assert w.scene.asked() == ["link", "link"] and w.scene.acks(RID2) == [(RID2, "asked", "")]
    assert w.p.api.state().key_print in fps(K_NEW2, SRV_NEW2), "вопрос остался о прежних ключах"


def test_a_newer_invitation_after_consent_supersedes_it_too(w):
    asked_and_ready(w.p)
    w.p.word("link_next", next_word(RID2, NEW2))
    assert [e.kind for e in w.st.events.emitted] == [SUPERSEDED]
    assert w.p.api.state().phase == "asked"


@pytest.mark.parametrize("text", [
    conf(K_NEW, SRV_NEW, wg(0x23), addr="10.99.1.2/30"),                     # другой адрес /30 — линк не сойдётся
    conf(K_NEW, SRV_NEW, wg(0x23), extra="PostUp = /bin/sh -c id\n"),       # ключ вне белого списка — исполнился бы
    STANDING,                                                                # тот же свой ключ — менять нечего
    conf(wg(0x41), SRV_OLD, wg(0x23)),                                       # ключ сервера прежний — переход наполовину
], ids=["address", "post_up", "same_private", "same_server_key"])
def test_bad_new_keys_are_declined_without_a_question(w, text):
    w.p.word("link_next", next_word(text=text, fp=FP_NEW))
    assert w.scene.acks() == [(RID, "declined", "conf")]
    assert w.scene.asked() == [] and w.scene.switches == [] and w.p.api.state() is None


def test_apply_makes_the_gateway_ready_and_closes_the_question(w):
    w.p.word("link_next", next_word())
    got = w.p.answer(True)
    assert (got.section, got.accepted) == ("link", True)
    assert w.scene.acks()[-1] == (RID, "ready", "") and w.scene.closed() == [("link", "answered")]
    assert w.p.api.state().phase == "ready" and w.scene.switches == [], "согласие без link_go тронуло линк"
    assert w.p.question() is None


def test_consent_given_is_busy_for_an_update_and_a_question_is_not(w):
    """`link_go` может прийти посреди установки обновления: готовая к переключению смена — «занят» (как в 4.2.0)."""
    w.p.word("link_next", next_word())
    assert w.p.api.busy() is False
    w.p.answer(True)
    assert w.p.api.state().phase == "ready" and w.p.api.busy() is True


def test_a_refusal_is_remembered_for_a_day_and_then_forgotten(w):
    w.p.word("link_next", next_word())
    w.p.answer(False)
    w.st.clock.shift(seconds=rekey_model.DECLINED_KEEP_S - 60)
    w.p.tick()
    w.p.word("link_next", next_word())
    assert w.scene.acks()[-1][:2] == (RID, "declined") and w.scene.asked() == ["link"], "отказ забыт раньше суток"
    w.st.clock.shift(seconds=120)
    w.p.tick()
    assert w.p.api.state() is None
    w.p.word("link_next", next_word())
    assert w.scene.acks()[-1] == (RID, "asked", "") and w.scene.asked() == ["link", "link"]


def test_cancel_declines_and_the_same_number_is_refused_again_without_asking(w):
    """Сервер, не получивший ответа при лежащем канале, повторит тот же номер — отказ без нового вопроса."""
    w.p.word("link_next", next_word())
    w.p.answer(False)
    assert w.scene.acks()[-1][:2] == (RID, "declined") and w.scene.closed() == [("link", "answered")]
    w.p.word("link_next", next_word())
    assert w.scene.acks()[-1][:2] == (RID, "declined"), "отказ забыт"
    assert w.scene.asked() == ["link"], "человека спросили второй раз о том, от чего он отказался"
    w.p.word("link_next", next_word(RID3, NEW2))
    assert w.scene.acks(RID3) == [(RID3, "asked", "")] and w.scene.asked() == ["link", "link"]


def test_an_answer_to_another_value_is_stale_and_changes_nothing(w):
    w.p.word("link_next", next_word())
    with pytest.raises(ApiError) as e:
        w.p.asker.answer("link", "0" * 16, True)
    assert (e.value.name, (e.value.data or {}).get("why")) == ("failed", "stale")
    assert w.p.api.state().phase == "asked" and w.scene.acks() == [(RID, "asked", "")]


def test_the_question_expires_after_a_day_once(w):
    w.p.word("link_next", next_word())
    w.st.clock.shift(seconds=rekey_model.ASKED_KEEP_S - 60)
    w.p.tick()
    assert w.p.api.state() is not None and w.st.events.emitted == []
    w.st.clock.shift(seconds=120)
    w.p.tick()
    w.p.tick()
    assert [(e.kind, e.variant) for e in w.st.events.emitted] == [(WITHDRAWN, "expired")]
    assert w.scene.closed() == [("link", "expired")] and w.p.api.state() is None


def test_consent_without_link_go_expires_after_a_day_and_never_touches_the_link(w):
    asked_and_ready(w.p)
    w.scene.alive = False
    w.st.clock.shift(seconds=rekey_model.ASKED_KEEP_S + 60)
    w.p.tick()
    assert [(e.kind, e.variant) for e in w.st.events.emitted] == [(WITHDRAWN, "expired")]
    assert w.scene.switches == [] and w.p.api.state() is None


def test_link_cancel_withdraws_only_the_named_question_once(w):
    w.p.word("link_next", next_word())
    w.p.word("link_cancel", server_word("link_cancel", {"id": "000000000000"}))
    assert w.p.api.state().phase == "asked" and w.st.events.emitted == []
    w.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    w.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    assert [(e.kind, e.variant) for e in w.st.events.emitted] == [(WITHDRAWN, "cancelled")]
    assert w.scene.closed() == [("link", "server")] and w.p.api.state() is None


def test_link_cancel_after_a_refusal_says_nothing(w):
    w.p.word("link_next", next_word())
    w.p.answer(False)
    w.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    assert w.st.events.emitted == [], "о снятом отказе сказано человеку"


def test_link_cancel_while_switched_is_not_taken(w):
    """Линк уже на новых ключах: отзыв не возвращает его — решает ответ сервера или срок."""
    switched(w.st, w.p)
    w.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    assert w.p.api.state().phase == "switched" and len(w.scene.switches) == 1


def test_the_i1_delivery_goes_without_a_question(w):
    w.p.word("link_next", next_word(auto="i1"))
    assert w.scene.acks() == [(RID, "ready", "")] and w.scene.asked() == []
    rk = w.p.api.state()
    assert (rk.phase, rk.auto) == ("ready", "i1")


@pytest.mark.parametrize("auto", [None, "i1"])
def test_another_change_while_switched_is_declined_busy(w, auto):
    """Посреди переключения другой номер (не ключи нового подключения) переход не перебивает."""
    switched(w.st, w.p)
    w.p.word("link_next", next_word(RID2, NEW2, auto=auto))
    assert w.scene.acks(RID2) == [(RID2, "declined", "busy")]
    rk = w.p.api.state()
    assert rk.phase == "switched" and rk.key_print in fps(K_NEW, SRV_NEW)


def test_no_change_means_one_state_read_and_no_host(w):
    w.p.tick()
    assert w.p.api.state() is None and w.p.api.busy() is False
    assert w.scene.gwhost.calls == [], "такт без перехода ходил к службе хоста"
    assert w.scene.switches == [] and K_OLD not in str(w.st.events.emitted)
