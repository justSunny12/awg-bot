"""Последнее слово бота о Telegram (`Adapter.heard`) — по каждому ответу «кто ты» (`adapter_up`).

Цена ошибки: молчание бота агенту выдано за «Telegram не отвечает» — администратор идёт чинить аплинк, который в
порядке; слово прежнего процесса бота пережило смену токена или выключение — снимок говорит о боте, которого нет;
переспрос после возврата связи не выносит итог положенного токена — служба хоста держит отложенный файл до
перезапуска бота.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram import model
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.wire.gwchan import snapshot
from awgbot.agent.channels.telegram.store import LINK, Store
from tests5.kit import fake

from . import _make
from ._make import Absent, BOT_ID, OLD_TOKEN, TOKEN


def info(ok: bool = True, why: str = "") -> AdapterInfo:
    return AdapterInfo(provider="telegram", bot_id=BOT_ID if ok else None, username="dummy_bot", name="DUMMY",
                       ok=ok, why=why)                     # type: ignore[arg-type]


OK = info()
REFUSED = info(False, "refused")
UNREACHABLE = info(False, "unreachable")
SILENT_WHY = info(False, "")


def bot(*identities: AdapterInfo) -> object:
    """Соединение бота: на «кто ты» отвечает по порядку (последний ответ — на все следующие)."""
    ui = fake(telegram_api.Ui)
    for i in identities:
        ui.answer("identity", i)
    return ui


@pytest.mark.parametrize("answer, heard", [(OK, "ok"), (REFUSED, "refused"), (UNREACHABLE, "unreachable"),
                                           (SILENT_WHY, "unreachable")],
                         ids=["ok", "refused", "unreachable", "no-why"])
def test_the_word_follows_each_answer_of_the_bot(tmp_path, answer, heard):
    st = _make.stand_tg(tmp_path, role="gateway", ui=bot(OK, answer))
    st.api.adapter_up()
    assert st.api.adapter().heard == "ok"
    st.api.adapter_up()
    now = st.api.adapter()
    assert (now.on, now.heard) == (True, heard), now


def test_a_bot_that_does_not_answer_is_unknown_not_unreachable(tmp_path):
    st = _make.stand_tg(tmp_path, role="gateway", ui=bot(OK, UNREACHABLE))
    st.api.adapter_up()
    st.api.adapter_up()
    assert st.api.adapter().heard == "unreachable"
    st.ui_place.plug(Absent(telegram_api.Ui))
    st.api.adapter_up()
    now = st.api.adapter()
    assert now.on and now.heard is None, "молчание бота выдано за слово о Telegram"


def test_before_the_first_answer_the_word_is_unknown(tmp_path):
    st = _make.stand_tg(tmp_path, role="gateway", ui=bot(OK))
    st.api.adapter_up()
    Store(st.kernel).put(LINK, {})
    assert st.api.adapter().heard is None


def test_an_adapter_turned_off_has_no_word(tmp_path):
    host = _make.bot_host()
    host.answer("unit.adapter_off", True)
    st = _make.stand_tg(tmp_path, role="gateway", host=host, ui=bot(OK))
    st.api.adapter_up()
    assert st.api.adapter().heard == "ok"
    st.api.adapter_off()
    now = st.api.adapter()
    assert (now.on, now.heard) == (False, None), now
    assert "heard" not in Store(st.kernel).get(LINK), "слово выключенного бота осталось в состоянии"


def test_a_word_out_of_the_list_is_unknown(tmp_path):
    st = _make.stand_tg(tmp_path, role="gateway", ui=bot(OK))
    st.api.adapter_up()
    Store(st.kernel).put(LINK, {"heard": "maybe"})
    assert st.api.adapter().heard is None


def test_a_lay_drops_the_word_of_the_previous_bot(tmp_path):
    host = _make.bot_host()
    st = _make.stand_tg(tmp_path, role="gateway", host=host, ui=bot(OK))
    host.restarted.clear()
    st.api.adapter_up()
    assert st.api.adapter().heard == "ok"
    got = st.api.adapter_lay(TOKEN)
    assert got.waiting and got.heard is None, "слово прежнего процесса бота пережило смену токена"


def test_the_same_word_is_not_written_again(tmp_path, monkeypatch):
    """Переспрос на каждом такте монитора с тем же ответом — слово не переписывается."""
    st = _make.stand_tg(tmp_path, role="gateway", ui=bot(OK))
    st.api.adapter_up()
    seen: list[str] = []
    real = Store.put

    def put(self, key, value):
        seen.append(key)
        return real(self, key, value)
    monkeypatch.setattr(Store, "put", put)
    st.api.adapter_up()
    assert Store(st.kernel).get(LINK) == {"heard": "ok"}
    assert LINK not in seen


def test_a_reask_after_unreachable_with_ok_gives_ok_and_settles_the_lay(tmp_path):
    host = _make.bot_host()
    st = _make.stand_tg(tmp_path, role="gateway", host=host)
    host.restarted.clear()
    st.api.adapter_lay(TOKEN)
    ui = bot(UNREACHABLE, OK)
    st.ui_place.plug(ui)
    st.api.adapter_up()
    now = st.api.adapter()
    assert (now.waiting, now.heard) == (True, "unreachable"), now
    assert host.calls_of("unit.adapter_settle") == []
    st.api.adapter_up()                                   # такт монитора: то же соединение, связь вернулась
    now = st.api.adapter()
    assert (now.waiting, now.refused, now.heard, now.number) == (False, False, "ok", BOT_ID), now
    assert [c["accepted"] for c in host.calls_of("unit.adapter_settle")] == [True]


def test_a_refused_lay_says_refused(tmp_path):
    host = _make.bot_host()
    st = _make.stand_tg(tmp_path, role="gateway", host=host)
    host.restarted.clear()
    st.api.adapter_lay(TOKEN)
    st.ui_place.plug(bot(REFUSED))
    st.api.adapter_up()
    now = st.api.adapter()
    assert (now.on, now.refused, now.heard) == (False, True, None), now
    assert Store(st.kernel).get(LINK).get("heard") == "refused"


def test_the_word_of_a_new_bot_goes_away_with_its_connection_while_waiting(tmp_path):
    host = _make.bot_host()
    st = _make.stand_tg(tmp_path, role="gateway", host=host)            # бота нет при постановке
    host.restarted.clear()
    absent = st.ui_place.get()
    st.api.adapter_lay(TOKEN)
    st.ui_place.plug(bot(UNREACHABLE))
    st.api.adapter_up()
    assert st.api.adapter().heard == "unreachable"
    st.ui_place.plug(None)                                              # соединение бота закрылось
    assert st.ui_place.get() is absent, "заглушка «бота нет» — та же, что при постановке"
    st.api.adapter_up()                                                 # такт монитора
    now = st.api.adapter()
    assert (now.waiting, now.heard) == (True, None), "слово ушедшего соединения пережило его"
    assert host.calls_of("unit.adapter_settle") == []


def test_a_refused_lay_with_the_previous_bot_back_has_no_word(tmp_path):
    host = _make.bot_host()
    st = _make.stand_tg(tmp_path, role="gateway", host=host)
    host.restarted.clear()
    st.api.adapter_lay(TOKEN)
    st.ui_place.plug(bot(OK))
    st.api.adapter_up()
    assert st.api.adapter().number == BOT_ID
    st.api.adapter_lay(OLD_TOKEN)
    st.ui_place.plug(bot(REFUSED))
    st.api.adapter_up()
    now = st.api.adapter()
    assert host.calls_of("unit.adapter_settle")[-1]["accepted"] is False
    assert (now.on, now.refused, now.heard) == (True, True, None), now
    assert Store(st.kernel).get(LINK) == {"refused": True}


def test_the_list_of_words_is_the_same_on_the_wire():
    assert get_args(model.Heard) == snapshot.HEARD
