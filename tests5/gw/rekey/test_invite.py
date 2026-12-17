"""Приглашение сменить ключи линка (`link_next`): приём без вопроса, тот же номер, замена, отзыв сервером, срок.

Цена ошибки: живой линк тронут до `link_go` — шлюз без связи; приглашение повисает в ожидании человека, которого
никто не спросит, — сервер ждёт ответа, смена не идёт; отказ забыт, и сервер, повторив тот же номер, снова гоняет
переключение, которое уже не встало; ключи с другим адресом /30 или с ключом вне белого списка (`PostUp` от root)
приняты; об отзыве и сроке приглашения, которого человек не видел, шлюз пишет в чат.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.rekey import model as rekey_model

from ._make import (FP_NEW, K_NEW, K_NEW2, K_OLD, NEW2, RID, RID2, RID3, SRV_NEW, SRV_NEW2, SRV_OLD,
                    STANDING, conf, fps, invited, next_word, server_word, switched, wg)


def test_new_keys_are_taken_at_once_and_the_live_link_stays_untouched(w):
    w.p.word("link_next", next_word())
    assert w.scene.acks() == [(RID, "ready", "")], "серверу не ушло «готов» — смена ждала бы человека"
    assert w.scene.switches == [], "живой линк переставлен до link_go"
    rk = w.p.api.state()
    assert (rk.phase, rk.auto) == ("ready", "")
    assert rk.key_print in fps(K_NEW, SRV_NEW)
    assert w.st.events.emitted == [], "о приёме приглашения сказано человеку"


def test_the_endpoint_allowed_ips_and_keepalive_of_the_invitation_do_not_matter(w):
    """Документ мог сменить их, пока шлюз был не на связи: отказ из-за них не дал бы сменить ключи никогда."""
    w.p.word("link_next", next_word(text=conf(K_NEW, SRV_NEW, wg(0x23), endpoint="vpn3.example.org:51999",
                                              allowed="10.99.0.1/32, 192.168.70.0/24", keepalive="25-35")))
    assert w.scene.acks() == [(RID, "ready", "")]


def test_the_same_change_again_is_answered_by_its_state(w):
    """Сессия упала между приглашением и ответом, сервер повторил тот же номер: ответ — своё состояние, запись та
    же."""
    w.p.word("link_next", next_word())
    at = w.p.api.state()
    w.st.clock.shift(seconds=60)
    w.p.word("link_next", next_word())
    assert w.scene.acks() == [(RID, "ready", ""), (RID, "ready", "")]
    assert w.p.api.state() == at
    switched(w.st, w.p)
    w.p.word("link_next", next_word())
    assert w.scene.acks()[-1] == (RID, "ready", "") and w.p.api.state().phase == "switched"


@pytest.mark.parametrize("auto", ["", "i1"])
def test_a_newer_invitation_replaces_the_taken_one_silently(w, auto):
    w.p.word("link_next", next_word(auto=auto or None))
    w.p.word("link_next", next_word(RID2, NEW2))
    assert w.st.events.emitted == [], "о замене приглашения, которого человек не видел, сказано в чат"
    assert w.scene.acks(RID2) == [(RID2, "ready", "")]
    rk = w.p.api.state()
    assert rk.key_print in fps(K_NEW2, SRV_NEW2) and (rk.phase, rk.auto) == ("ready", ""), "остались прежние ключи"


@pytest.mark.parametrize("text", [
    conf(K_NEW, SRV_NEW, wg(0x23), addr="10.99.1.2/30"),                     # другой адрес /30 — линк не сойдётся
    conf(K_NEW, SRV_NEW, wg(0x23), extra="PostUp = /bin/sh -c id\n"),       # ключ вне белого списка — исполнился бы
    STANDING,                                                                # тот же свой ключ — менять нечего
    conf(wg(0x41), SRV_OLD, wg(0x23)),                                       # ключ сервера прежний — переход наполовину
], ids=["address", "post_up", "same_private", "same_server_key"])
def test_bad_new_keys_are_declined(w, text):
    w.p.word("link_next", next_word(text=text, fp=FP_NEW))
    assert w.scene.acks() == [(RID, "declined", "conf")]
    assert w.scene.switches == [] and w.p.api.state() is None


def test_the_same_number_again_does_not_extend_the_term(w):
    """Сервер повторяет `link_next` каждой новой сессией: срок принятых ключей — от первого приглашения, иначе
    повторы держали бы «занят» для обновления шлюза без конца."""
    w.p.word("link_next", next_word())
    w.st.clock.shift(seconds=rekey_model.READY_KEEP_S - 60)
    w.p.word("link_next", next_word())
    w.st.clock.shift(seconds=120)
    w.p.tick()
    assert w.p.api.state() is None, "повтор того же номера продлил срок"


def test_taken_keys_are_busy_for_an_update(w):
    """`link_go` может прийти посреди установки обновления: принятая смена — «занят» (как в 4.2.0)."""
    assert w.p.api.busy() is False
    invited(w.p)
    assert w.p.api.state().phase == "ready" and w.p.api.busy() is True


def _refused(w):
    invited(w.p)
    w.scene.outcomes = ["failed"]
    w.p.word("link_go", server_word("link_go", {"id": RID}))
    assert w.p.api.state().phase == "declined"


@pytest.mark.parametrize("why", [None, "declined", 7], ids=["former_mark", "former_code", "not_a_code"])
def test_a_mark_without_a_known_code_repeats_the_refusal_without_a_reason(w, why):
    """Метка отказа без кода (прежнего вида) или с кодом вне перечня: повтор номера — отказ без причины (сервер
    прочтёт `unknown`), ответ не падает."""
    from awgbot.agent.gw.rekey.store import Store
    _refused(w)
    store = Store(w.st.kernel, clock=w.st.clock.clock)
    rec = dict(store.rec())
    rec.pop("why", None)
    if why is not None:
        rec["why"] = why
    with store.tx():
        store.put(rec)
    w.p.word("link_next", next_word())
    last = w.scene.said("link_ack")[-1]
    assert last["state"] == "declined" and "why" not in last


def test_a_refusal_is_remembered_for_a_day_and_then_forgotten(w):
    """Ключи не встали — тот же номер ещё сутки получает тот же отказ (с кодом причины) без работы; потом —
    принимается снова."""
    _refused(w)
    first = w.scene.acks()[-1]
    assert first[1] == "declined" and first[2] not in ("", "unknown")
    w.st.clock.shift(seconds=rekey_model.DECLINED_KEEP_S - 60)
    w.p.tick()
    w.p.word("link_next", next_word())
    assert w.scene.acks()[-1] == first, "повтор отказа без той же причины или отказ забыт раньше суток"
    assert len(w.scene.switches) == 1, "повтор отказанного номера снова переставлял линк"
    w.st.clock.shift(seconds=120)
    w.p.tick()
    assert w.p.api.state() is None
    w.p.word("link_next", next_word())
    assert w.scene.acks()[-1] == (RID, "ready", "")


def test_another_number_after_a_refusal_is_taken(w):
    _refused(w)
    w.p.word("link_next", next_word(RID3, NEW2))
    assert w.scene.acks(RID3) == [(RID3, "ready", "")]


@pytest.mark.parametrize("auto", ["", "i1"])
def test_taken_keys_without_link_go_expire_after_a_day_silently_and_never_touch_the_link(w, auto):
    w.p.word("link_next", next_word(auto=auto or None))
    w.scene.alive = False
    w.st.clock.shift(seconds=rekey_model.READY_KEEP_S - 60)
    w.p.tick()
    assert w.p.api.state() is not None
    w.st.clock.shift(seconds=120)
    w.p.tick()
    w.p.tick()
    assert w.st.events.emitted == [], "о сроке приглашения говорит сервер, не шлюз"
    assert w.scene.switches == [] and w.p.api.state() is None and w.p.api.busy() is False


def test_link_cancel_withdraws_only_the_named_change_silently(w):
    w.p.word("link_next", next_word())
    w.p.word("link_cancel", server_word("link_cancel", {"id": "000000000000"}))
    assert w.p.api.state().phase == "ready"
    w.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    w.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    assert w.st.events.emitted == [], "об отзыве говорит сервер, не шлюз"
    assert w.p.api.state() is None and w.scene.switches == []


def test_link_cancel_after_a_refusal_drops_the_mark_silently(w):
    _refused(w)
    before = list(w.st.events.emitted)
    w.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    assert w.st.events.emitted == before and w.p.api.state() is None


def test_link_cancel_while_switched_is_not_taken(w):
    """Линк уже на новых ключах: отзыв не возвращает его — решает ответ сервера или срок."""
    switched(w.st, w.p)
    w.p.word("link_cancel", server_word("link_cancel", {"id": RID}))
    assert w.p.api.state().phase == "switched" and len(w.scene.switches) == 1


def test_the_i1_delivery_keeps_its_mark(w):
    w.p.word("link_next", next_word(auto="i1"))
    assert w.scene.acks() == [(RID, "ready", "")]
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
