"""Порт `gw.join.Past` (`gw/cfg/serves.py::Past`): новая команда подключения снимает вопросы прежнего сервера.

Цена ошибки: вопрос прежнего сервера висит, пока шлюз подключается заново, — ответ на него применяет значение сервера,
от которого ушли, и уходит ответом новому; мёртвый аплинк такт аварийно ставит из старого вопроса посреди сопряжения;
снятие стирает памятки «оставить своё» — новый сервер с тем же значением снова переписал бы своё человека молча
(аплинк, почта) или спросил бы заново.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg import decide, serves
from awgbot.agent.gw.cfg.model import UPLINK_DEAD_S
from awgbot.agent.wire.gwchan import prints

from ._docs import mail
from ._make import ADMIN2, DEAD, MOVED_UPLINK, Rig, document

SECTIONS = ("uplink", "admin", "mail")


def _three_questions(rig: Rig) -> None:
    """Документ 9 спросил об аплинке; вопросы о почте и администраторе — тем же путём `decide.hold`."""
    ack = rig.send(document(gen=9, uplink=MOVED_UPLINK))
    assert ack is not None and "uplink" in ack.wait, ack
    ctx = rig.st.api._ctx
    other = mail("other@example.org")
    decide.hold(ctx, "mail", decide.mail_value(other), "d" * 16, "e" * 16, 9, ack.hash)
    decide.hold(ctx, "admin", decide.admin_value(ADMIN2), "f" * 16, "0" * 16, 9, ack.hash)   # type: ignore[arg-type]
    assert set(ctx.store.wait()) == set(SECTIONS)


def test_forget_takes_down_every_question_as_closed_by_the_server_and_keeps_the_memos(rig):
    _three_questions(rig)
    ctx = rig.st.api._ctx
    decide.remember(ctx, "mail", "1" * 16)
    decide.remember(ctx, "uplink", "2" * 16)
    memos, doc_memo = ctx.store.declined(), ctx.store.doc()
    assert doc_memo, "памятки документа нет — проверять нечего"
    closed = len(rig.scene.closed())
    serves.Past(rig.st.api).forget()
    assert ctx.store.wait() == {} and ctx.store.pending() == {}, "вопрос прежнего сервера пережил новую команду"
    assert sorted(rig.scene.closed()[closed:]) == sorted((s, "server") for s in SECTIONS)
    assert ctx.store.declined() == memos, "памятки «оставить своё» стёрты снятием"
    assert ctx.store.doc() == doc_memo, "памятка документа стёрта снятием"
    assert rig.asker().pending() == []


def test_after_forget_a_dead_uplink_puts_nothing_and_answers_nobody(rig):
    _three_questions(rig)
    serves.Past(rig.st.api).forget()
    before = len(rig.scene.acks())
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S * 2)
    assert rig.scene.calls("gwhost.uplink_put") == [], "аплинк прежнего сервера поставлен после новой команды"
    assert rig.scene.acks()[before:] == [], "ответ серверу на снятый вопрос"


def test_forget_without_questions_writes_nothing(rig):
    commits: list[object] = []
    rig.st.kernel.on_commit(commits.append)
    serves.Past(rig.st.api).forget()
    assert commits == [] and rig.scene.closed() == []


def test_forget_rolls_back_with_the_transaction_of_the_caller(rig):
    _three_questions(rig)
    ctx = rig.st.api._ctx
    with pytest.raises(RuntimeError):
        with rig.st.kernel.tx(owner="gw.join"):
            serves.Past(rig.st.api).forget()
            raise RuntimeError("DUMMY")
    assert set(ctx.store.wait()) == set(SECTIONS), "снятие пережило откат транзакции новой команды"
    assert decide.held(ctx, "uplink")[0]["server"] == prints.uplink_print(MOVED_UPLINK)
