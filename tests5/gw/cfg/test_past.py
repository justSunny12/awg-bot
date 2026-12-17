"""Порт `gw.join.Past` (`gw/cfg/serves.py::Past`): новая команда подключения стирает присланный и не вставший аплинк
прежнего сервера.

Цена ошибки: мёртвый аплинк такт ставит из записи прежнего сервера посреди сопряжения с новым и шлёт ему «применено»
за чужой документ; снятие стирает памятку применённого документа — снимок новому серверу называет не то.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg import serves
from awgbot.agent.gw.cfg.model import UPLINK_DEAD_S
from awgbot.agent.gw.host.model import UplinkPut
from awgbot.agent.wire.gwchan import prints

from ._make import DEAD, MOVED_UPLINK, Rig, document


def _held(rig: Rig) -> None:
    """Документ 9 прислал аплинк, который не встал, — он в записи."""
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=9, uplink=MOVED_UPLINK))
    assert rig.held() is not None
    rig.scene.up_put = UplinkPut(state="applied")


def test_forget_drops_the_held_uplink_and_keeps_the_document_memo(rig):
    _held(rig)
    doc_memo = rig.st.api._ctx.store.doc()
    assert doc_memo, "памятки документа нет — проверять нечего"
    serves.Past(rig.st.api).forget()
    assert rig.held() is None, "аплинк прежнего сервера пережил новую команду"
    assert rig.st.api._ctx.store.doc() == doc_memo, "памятка документа стёрта"


def test_after_forget_a_dead_uplink_puts_nothing_and_answers_nobody(rig):
    _held(rig)
    serves.Past(rig.st.api).forget()
    before, puts = len(rig.scene.acks()), len(rig.scene.calls("gwhost.uplink_put"))
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S * 2)
    assert len(rig.scene.calls("gwhost.uplink_put")) == puts, "аплинк прежнего сервера поставлен после новой команды"
    assert rig.scene.acks()[before:] == [], "ответ серверу за документ прежнего"


def test_forget_without_a_held_uplink_writes_nothing(rig):
    commits: list[object] = []
    rig.st.kernel.on_commit(commits.append)
    serves.Past(rig.st.api).forget()
    assert commits == []


def test_forget_rolls_back_with_the_transaction_of_the_caller(rig):
    _held(rig)
    with pytest.raises(RuntimeError):
        with rig.st.kernel.tx(owner="gw.join"):
            serves.Past(rig.st.api).forget()
            raise RuntimeError("DUMMY")
    got = rig.held()
    assert got is not None and got.server == prints.uplink_print(MOVED_UPLINK), "стирание пережило откат"
