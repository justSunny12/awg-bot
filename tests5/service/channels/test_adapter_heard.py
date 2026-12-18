"""Последнее слово бота о Telegram (`Adapter.heard`) — по каждому ответу «кто ты» (`adapter_up`).

Цена ошибки: молчание бота агенту выдано за «Telegram не отвечает» — администратор идёт чинить аплинк, который в
порядке; слово прежнего процесса бота пережило смену токена или выключение — агент держит слово о боте, которого нет;
переспрос после возврата связи не выносит итог положенного токена — служба хоста держит отложенный файл до
перезапуска бота.
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.channels.telegram.store import LINK, Store
from tests5.kit import fake

from . import _make
from ._make import Absent, BOT_ID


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
    st = _make.stand_tg(tmp_path, ui=bot(OK, answer))
    st.api.adapter_up()
    assert st.api.adapter().heard == "ok"
    st.api.adapter_up()
    now = st.api.adapter()
    assert (now.on, now.heard) == (True, heard), now


def test_a_bot_that_does_not_answer_is_unknown_not_unreachable(tmp_path):
    st = _make.stand_tg(tmp_path, ui=bot(OK, UNREACHABLE))
    st.api.adapter_up()
    st.api.adapter_up()
    assert st.api.adapter().heard == "unreachable"
    st.ui_place.plug(Absent(telegram_api.Ui))
    st.api.adapter_up()
    now = st.api.adapter()
    assert now.on and now.heard is None, "молчание бота выдано за слово о Telegram"


def test_before_the_first_answer_the_word_is_unknown(tmp_path):
    st = _make.stand_tg(tmp_path, ui=bot(OK))
    st.api.adapter_up()
    Store(st.kernel).put(LINK, {})
    assert st.api.adapter().heard is None


def test_an_adapter_turned_off_has_no_word(tmp_path):
    host = _make.bot_host()
    host.answer("unit.adapter_off", True)
    st = _make.stand_tg(tmp_path, host=host, ui=bot(OK))
    st.api.adapter_up()
    assert st.api.adapter().heard == "ok"
    st.api.adapter_off()
    now = st.api.adapter()
    assert (now.on, now.heard) == (False, None), now
    assert "heard" not in Store(st.kernel).get(LINK), "слово выключенного бота осталось в состоянии"


def test_a_word_out_of_the_list_is_unknown(tmp_path):
    st = _make.stand_tg(tmp_path, ui=bot(OK))
    st.api.adapter_up()
    Store(st.kernel).put(LINK, {"heard": "maybe"})
    assert st.api.adapter().heard is None



def test_the_same_word_is_not_written_again(tmp_path, monkeypatch):
    """Переспрос с тем же ответом — слово не переписывается."""
    st = _make.stand_tg(tmp_path, ui=bot(OK))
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
