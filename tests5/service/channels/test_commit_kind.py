"""Вид коммитов бота установки: смена слова бота о Telegram и смена имени бота — данные (их несёт снимок шлюза и
слово роли серверу); то же слово — коммита нет.

Цена ошибки: смена бота или его связи с мессенджером доезжает до сервера только тактом монитора — минуты карточка
шлюза говорит о прежнем боте; то же слово каждым тактом — снимок серверу на каждом такте.
"""
from __future__ import annotations

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import AdapterInfo
from awgbot.agent.kernel.db import DATA, Commit
from tests5.kit import fake

from . import _make
from ._make import BOT_ID

OK = AdapterInfo(provider="telegram", bot_id=BOT_ID, username="dummy_bot", name="DUMMY", ok=True,
                 why="")                                                       # type: ignore[arg-type]
UNREACHABLE = AdapterInfo(provider="telegram", bot_id=None, username="dummy_bot", name="DUMMY", ok=False,
                          why="unreachable")                                   # type: ignore[arg-type]
RENAMED = AdapterInfo(provider="telegram", bot_id=BOT_ID, username="dummy_two_bot", name="DUMMY", ok=True,
                      why="")                                                  # type: ignore[arg-type]


def _bot(*answers: AdapterInfo) -> object:
    ui = fake(telegram_api.Ui)
    for a in answers:
        ui.answer("identity", a)
    return ui


def _own(st) -> list[Commit]:
    got: list[Commit] = []
    st.kernel.on_commit(lambda c: got.append(c) if "channels.telegram" in c.owners else None)
    return got


def test_a_new_word_of_the_bot_is_a_data_commit_and_the_same_word_no_commit(tmp_path):
    st = _make.stand_tg(tmp_path, role="gateway", ui=_bot(OK, UNREACHABLE))
    st.api.adapter_up()
    got = _own(st)
    st.api.adapter_up()
    assert [c.kind for c in got] == [DATA], [(c.kind, sorted(c.owners)) for c in got]
    got.clear()
    st.api.adapter_up()
    assert got == [], "то же слово бота записано заново"


def test_a_new_name_of_the_bot_is_a_data_commit(tmp_path):
    st = _make.stand_tg(tmp_path, role="gateway", ui=_bot(OK, RENAMED))
    st.api.adapter_up()
    got = _own(st)
    st.api.adapter_up()
    assert [c.kind for c in got] == [DATA], [(c.kind, sorted(c.owners)) for c in got]
