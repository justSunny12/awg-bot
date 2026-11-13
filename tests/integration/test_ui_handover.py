"""Передача следов интерфейса бота другому хранилищу (common/uihand, bot/store/intake).

Отправитель кладёт рядом с базой получателя файл приёма; хранилище забирает его при
ближайшем открытии одной транзакцией по области и удаляет. Область `menus` — то, что
прежде делало слияние возврата с таблицей меню (берётся у реплики целиком), `all` — то,
что прежде делала подмена базы (снимок, пакет, восстановление другой линии).

Цена ошибки: приём, применённый дважды, — меню, которое бот уже сменил, откатывается к
переданному; приём, оставивший меню чатов, которых у отправителя нет, — бот правит
давно удалённые сообщения; нечитаемый файл, который читается на каждом открытии, —
строка журнала на каждый шаг бота.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import stat

import pytest

from awgbot.bot import store
from awgbot.common import uihand, uiport

pytestmark = pytest.mark.integration

A, B = 5550001, 5550002


def _filled(tmp_path) -> store.Store:
    """Хранилище при базе: меню и служебные двух чатов, история, снимок с записью сообщения."""
    st = store.for_base(str(tmp_path / "bot.db"))
    st.nav_touch(A, 10)
    st.nav_touch(A, 11)
    st.add_content_msg_id(A, 12)
    st.nav_touch(B, 20)
    st.add_content_msg_id(B, 21)
    st.list_snap_keep(A, "admin", "t", ["a", "b"])
    st.list_msg_put(A, 13, "2026-11-01T10:00:00+03:00", "x", "", [], "итог")
    return st


def _tables(st: store.Store) -> dict[str, int]:
    with st.files.read() as c:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("nav", "content", "nav_history", "list_snap", "list_msg")}


def _menus(chat: int, nav: int, content: list[int]) -> dict:
    return {"format": uihand.FORMAT, "ui_state": [{"chat_id": chat, "nav_message_id": nav,
                                                     "content_msg_ids": json.dumps(content) if content else None}],
            "state": {}}


def test_the_intake_lies_next_to_the_base_by_the_same_naming_rule(tmp_path):
    assert uiport.intake_for_base(tmp_path / "bot.db") == str(tmp_path / "ui-in.json")
    assert uiport.intake_for_base(tmp_path / "gw.db") == str(tmp_path / "gw.ui-in.json")
    assert store.for_base(str(tmp_path / "bot.db")).intake_path == str(tmp_path / "ui-in.json")


def test_menus_scope_makes_the_menus_exactly_the_given_ones_and_keeps_history_and_snapshots(tmp_path):
    st = _filled(tmp_path)
    path = uihand.hand_over(tmp_path / "bot.db", _menus(A, 99, [98]), uihand.MENUS)
    assert st.get_nav_message_id(A) == 99, "меню чата — не переданное"
    assert not os.path.exists(path), "файл приёма не удалён"
    assert st.get_nav_message_id(B) is None, "меню чата, которого у отправителя нет, осталось"
    assert st.pop_content_msg_ids(A) == [98] and st.pop_content_msg_ids(B) == []
    assert st.pop_nav_history(A) == [10, 11], "история меню ушла вместе с меню"
    got = _tables(st)
    assert got["list_snap"] == 1 and got["list_msg"] == 1, "снимки и записи сообщений ушли вместе с меню"


def test_all_scope_makes_the_store_exactly_the_given_traces(tmp_path):
    st = _filled(tmp_path)
    data = _menus(A, 99, [])
    data["state"] = {f"nav_history:{A}": "[97, 99]"}
    uihand.hand_over(tmp_path / "bot.db", data, uihand.ALL)
    assert st.get_nav_message_id(A) == 99 and st.get_nav_message_id(B) is None
    assert _tables(st) == {"nav": 1, "content": 0, "nav_history": 2, "list_snap": 0, "list_msg": 0}
    assert st.pop_nav_history(A) == [97, 99]


def test_the_same_file_is_not_applied_twice_and_a_second_handover_is(tmp_path):
    st = _filled(tmp_path)
    path = uihand.hand_over(tmp_path / "bot.db", _menus(A, 99, []), uihand.MENUS)
    keep = tmp_path / "same.json"
    shutil.copy(path, keep)
    assert st.get_nav_message_id(A) == 99
    st.nav_touch(A, 100)                                   # бот работал после приёма
    shutil.copy(keep, path)                                # удаление не дошло до диска — тот же файл на месте
    assert st.get_nav_message_id(A) == 100, "тот же приём применён второй раз — меню откатилось"
    assert not os.path.exists(path)
    uihand.hand_over(tmp_path / "bot.db", _menus(A, 99, []), uihand.MENUS)
    assert st.get_nav_message_id(A) == 99, "новая передача того же содержимого не принята"


def test_the_intake_comes_after_the_transfer_of_the_former_base(tmp_path):
    """Файл переноса и файл приёма рядом: перенос, затем приём — его область решает, что остаётся."""
    sample = os.path.join(os.path.dirname(__file__), "..", "fixtures", "ui-4.2.sample.json")
    shutil.copy(sample, tmp_path / "ui-4.2.json")
    uihand.hand_over(tmp_path / "bot.db", _menus(A, 7, []), uihand.ALL)
    st = store.for_base(str(tmp_path / "bot.db"))
    assert st.get_nav_message_id(A) == 7 and _tables(st)["list_snap"] == 0
    assert not (tmp_path / "ui-4.2.json").exists() and not (tmp_path / "ui-in.json").exists()


@pytest.mark.parametrize("body", ["{не json", json.dumps({"format": "x", "scope": "all"}),
                                  json.dumps({**_menus(A, 1, []), "scope": "other"})])
def test_an_unreadable_intake_is_set_aside_once_and_the_store_works(tmp_path, caplog, body):
    st = _filled(tmp_path)
    (tmp_path / "ui-in.json").write_text(body, encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="awgbot.db"):
        st.nav_touch(A, 30)
        st.nav_touch(A, 31)
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1, "строка журнала на каждое открытие"
    assert (tmp_path / "ui-in.json.bad").read_text(encoding="utf-8") == body, "разобрать нечего"
    assert not (tmp_path / "ui-in.json").exists()
    assert st.get_nav_message_id(A) == 31 and st.get_nav_message_id(B) == 20, "нечитаемый приём что-то тронул"


def test_a_handover_file_is_written_whole_with_private_rights_and_no_leftovers(tmp_path):
    path = uihand.hand_over(tmp_path / "bot.db", _menus(A, 1, []), uihand.MENUS)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    body = json.loads(open(path, encoding="utf-8").read())
    assert body["scope"] == uihand.MENUS and body["format"] == uihand.FORMAT and body["at"]
    uihand.hand_over(tmp_path / "bot.db", _menus(A, 2, []), uihand.MENUS)
    assert sorted(os.listdir(tmp_path)) == ["ui-in.json"], "временный файл записи остался"


def test_a_scope_outside_the_two_is_refused_before_anything_is_written(tmp_path):
    with pytest.raises(ValueError):
        uihand.hand_over(tmp_path / "bot.db", _menus(A, 1, []), "chats")
    assert os.listdir(tmp_path) == []


def test_without_the_bot_in_the_process_there_is_nothing_to_export(tmp_path, monkeypatch):
    _filled(tmp_path)
    assert uihand.export_at(tmp_path / "bot.db")["ui_state"]
    monkeypatch.setattr(uiport, "_provider", None)
    assert uihand.export_at(tmp_path / "bot.db") is None


def test_an_unreadable_store_exports_nothing_and_says_so(tmp_path, caplog):
    (tmp_path / "ui.db").write_bytes(b"not a database at all" * 10)
    with caplog.at_level(logging.WARNING, logger="awgbot.db"):
        assert uihand.export_at(tmp_path / "bot.db") is None
    assert [r for r in caplog.records if r.levelno == logging.WARNING and r.name == "awgbot.db"]


def test_without_and_menus_only_cut_exactly_what_they_name():
    data = {"format": uihand.FORMAT, "ui_state": [{"chat_id": 1, "nav_message_id": 2, "content_msg_ids": None}],
            "state": {"nav_history:1": "[2]", "list_snap:abc": "{}", "list_snap:m:1:2": "{}"}}
    assert uihand.without(data, ("list_snap:",))["state"] == {"nav_history:1": "[2]"}
    assert uihand.menus_only(data) == {"format": uihand.FORMAT, "ui_state": data["ui_state"], "state": {}}
    assert uihand.without(data, ())["state"] == data["state"]
