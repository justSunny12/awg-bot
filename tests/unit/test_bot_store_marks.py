"""Отметки интерфейса в хранилище бота (awgbot/bot/store/marks.py): каким сообщением чата бот
показал вопрос с сервера AWG, обещание «бот перезапускается».

- отметка одна на имя: новый показ заменяет прежний; `take` отдаёт её один раз и снимает;
- отпечаток показа (`tag`): итог чужого приглашения отметку не берёт, и она остаётся;
- файл хранилища прежней схемы (без таблицы отметок) получает её при первом открытии, прочие его
  записи на месте;
- клиент канала берёт отметку у объекта сервисов шлюза через шов хранилища (`shown_msg`); бота в
  процессе нет — ничего, а не отказ.

Цена ошибки: отметка, не снятая итогом, — следующий итог правит давно закрытое приглашение; итог
по чужому отпечатку — «ключи переключены» на месте приглашения, которое человек отклонил; файл
прежней схемы без таблицы — бот шлюза падает на первом показе вопроса после обновления.
"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from awgbot.bot import store
from awgbot.bot.store import _db

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    return store.Store(str(tmp_path / "bot-store.db"))


def test_a_mark_is_one_per_name_replaced_by_a_new_show_and_taken_once(st):
    st.question_msg_put("keep", 1, 10, "DUMMY-первый")
    st.question_msg_put("keep", 1, 11, "DUMMY-второй")
    assert st.question_msg_take("keep") == (1, 11, "DUMMY-второй")
    assert st.question_msg_take("keep") is None, "отметка отдана дважды"


def test_a_foreign_print_does_not_take_the_mark_and_leaves_it(st):
    st.question_msg_put("link", 1, 20, "приглашение", "ab12 cd34")
    assert st.question_msg_take("link", "ef56 7890") is None
    assert st.question_msg_take("link", "ab12 cd34") == (1, 20, "приглашение")


def test_drop_and_restart_wait(st):
    st.question_msg_put("link", 1, 20, "x", "ab12 cd34")
    st.question_msg_drop("link")
    assert st.question_msg_take("link") is None
    assert st.restart_wait_take() is None
    st.restart_wait_put(1, 30)
    assert st.restart_wait_take() == (1, 30) and st.restart_wait_take() is None


def test_a_store_of_the_former_schema_gets_the_marks_table_and_keeps_its_rows(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(_db.DDL.split("CREATE TABLE IF NOT EXISTS ui_mark")[0] + "PRAGMA user_version = 1;")
    con.execute("INSERT INTO nav (chat, message, at) VALUES (1, 5, '')")
    con.commit()
    con.close()
    st = store.Store(str(path))
    st.restart_wait_put(1, 7)
    assert st.get_nav_message_id(1) == 5 and st.restart_wait_take() == (1, 7)
    with sqlite3.connect(path) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == _db.SCHEMA_VERSION == 2


def test_the_channel_client_takes_the_mark_through_the_store_seam(tmp_path, monkeypatch):
    from awgbot.common import uiport
    from awgbot.domain.gateway import GatewayServices
    services = SimpleNamespace(db=SimpleNamespace(path=str(tmp_path / "bot.db")))
    shown = GatewayServices.shown_msg
    store.of(services).question_msg_put("link", 1, 40, "приглашение", "ab12 cd34")
    assert shown(services, "link", "ef56 7890") is None
    assert shown(services, "link", "ab12 cd34") == [1, 40, "приглашение"]
    monkeypatch.setattr(uiport, "_provider", None)            # процесс без бота (шлюз без бота)
    assert shown(services, "keep") is None
