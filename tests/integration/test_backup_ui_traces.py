"""Следы интерфейса бота в резервной копии и при её восстановлении (`state/ui.json` копии,
agent/backups/merge/ui.py, файл приёма хранилища бота).

Пока следы лежали в базе, копия несла строки меню чатов и ключи истории меню (снимков
списков в ней не было), а восстановление на той же линии оставляло их текущими, на
другой — брало из копии вместе с базой. Здесь проверяется то же правило на хранилище бота.

Цена ошибки: копия без меню — после восстановления на новом сервере бот рисует каждому
новое меню рядом с прежними живыми; восстановление на том же сервере, затёршее меню
копией, — бот правит сообщения, которых в чатах уже нет.
"""
from __future__ import annotations

import io
import json
import shutil
import tarfile

import pytest

import awgbot.common.config as cfg
from awgbot.agent.backups import _archive
from awgbot.agent.backups.merge import ui as merge_ui
from awgbot.bot import store
from awgbot.common import uihand
from awgbot.util import secrets_util
from tests.integration.test_restore_merge import fresh, world                 # noqa: F401 — приспособления
from tests.unit.test_snapshot_tool import PHRASE, _host

pytestmark = pytest.mark.integration
__all__ = ["fresh", "world"]

CHAT, OTHER = 5550001, 5550002


def _traces(db_path) -> store.Store:
    st = store.for_base(str(db_path))
    st.nav_touch(CHAT, 10)
    st.nav_touch(CHAT, 11)
    st.add_content_msg_id(CHAT, 12)
    st.list_snap_keep(CHAT, "admin", "t", ["a"])
    return st


def _intake(copy) -> dict | None:
    path = copy / "state" / "ui-in.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


# ── копия ───────────────────────────────────────────────────────────────────

def test_the_copy_carries_menus_and_history_and_no_snapshots(tmp_path, monkeypatch):
    _host(tmp_path, monkeypatch)
    st = _traces(tmp_path / "bot.db")
    from tools import snapshot
    out = tmp_path / "awg-bot-backup-main-x.tgz.enc"
    assert snapshot.main(["--out", str(out)]) == 0
    with tarfile.open(fileobj=io.BytesIO(secrets_util.decrypt(out.read_bytes(), passphrase=PHRASE)), mode="r:gz") as t:
        ui = json.loads(t.extractfile(_archive.UI_NAME).read())
    full = st.export(full=True)
    assert ui["ui_state"] == full["ui_state"]
    assert ui["state"] == {k: v for k, v in full["state"].items() if k.startswith("nav_history:")}
    assert any(k.startswith("list_snap:") for k in full["state"]), "контроль: снимок в хранилище есть"


def test_without_the_bot_in_the_process_the_copy_has_no_traces_file(tmp_path, monkeypatch):
    from awgbot.common import uiport
    monkeypatch.setattr(uiport, "_provider", None)
    assert _archive.ui_part(tmp_path / "bot.db") is None


# ── восстановление ──────────────────────────────────────────────────────────

def _copy_with_traces(world, tmp_path):
    _traces(world.db.path)
    copy = world.take_copy(tmp_path / "copy")
    (copy / _archive.UI_NAME).write_text(json.dumps(_archive.ui_part(world.db.path)), encoding="utf-8")
    return copy


def test_on_the_same_line_the_menus_of_the_bot_stay_current(world, tmp_path):
    copy = _copy_with_traces(world, tmp_path)
    world.run(copy)
    assert _intake(copy) is None, "на той же линии следы копии легли бы поверх текущих"


def test_on_another_line_the_store_becomes_the_traces_of_the_copy(world, fresh, tmp_path, monkeypatch):
    copy = _copy_with_traces(world, tmp_path)
    monkeypatch.setattr(cfg, "AWG_DIR", str(fresh.awg))
    fresh.run(copy)
    got = _intake(copy)
    assert got is not None and got["scope"] == uihand.ALL
    want = json.loads((copy / _archive.UI_NAME).read_text(encoding="utf-8"))
    assert got["ui_state"] == want["ui_state"] and got["state"] == want["state"]
    # хранилище нового сервера, забрав файл, — ровно следы копии
    live = tmp_path / "live-new"
    live.mkdir()
    shutil.copy(copy / "state" / "ui-in.json", live / "ui-in.json")
    st = store.for_base(str(live / "bot.db"))
    assert st.get_nav_message_id(CHAT) == 11 and st.pop_content_msg_ids(CHAT) == [12]
    assert st.pop_nav_history(CHAT) == [10, 11]


def test_a_copy_without_traces_on_another_line_empties_the_menus(tmp_path):
    """Копия без следов — меню в ней не было: на другой линии хранилище становится пустым,
    как прежде база копии без строк меню."""
    copy = tmp_path / "copy"
    (copy / "state").mkdir(parents=True)
    assert merge_ui.lay(str(copy), same_line=False) == str(copy / "state" / "ui-in.json")
    got = _intake(copy)
    assert got["ui_state"] == [] and got["state"] == {} and got["scope"] == uihand.ALL


def test_the_traces_of_a_4_2_copy_come_from_the_transfer_file_of_its_step(tmp_path):
    copy = tmp_path / "copy"
    (copy / "state").mkdir(parents=True)
    moved = {"format": uihand.FORMAT, "ui_state": [{"chat_id": CHAT, "nav_message_id": 5, "content_msg_ids": None}],
             "state": {f"nav_history:{CHAT}": "[5]"}}
    (copy / "state" / "ui-4.2.json").write_text(json.dumps(moved), encoding="utf-8")
    merge_ui.lay(str(copy), same_line=False)
    got = _intake(copy)
    assert got["ui_state"] == moved["ui_state"] and got["state"] == moved["state"]


@pytest.mark.parametrize("body", ["{не json", json.dumps({"format": "x"})])
def test_an_unreadable_traces_file_of_the_copy_leaves_the_store_alone(tmp_path, body):
    copy = tmp_path / "copy"
    (copy / "state").mkdir(parents=True)
    (copy / _archive.UI_NAME).write_text(body, encoding="utf-8")
    assert merge_ui.lay(str(copy), same_line=False) == "" and _intake(copy) is None


def test_snapshots_in_a_traces_file_do_not_reach_the_store(tmp_path):
    copy = tmp_path / "copy"
    (copy / "state").mkdir(parents=True)
    data = {"format": uihand.FORMAT, "ui_state": [], "state": {"list_snap:abc": "{}", f"nav_history:{CHAT}": "[1]"}}
    (copy / _archive.UI_NAME).write_text(json.dumps(data), encoding="utf-8")
    merge_ui.lay(str(copy), same_line=False)
    assert _intake(copy)["state"] == {f"nav_history:{CHAT}": "[1]"}


def test_a_leftover_intake_of_an_interrupted_merge_is_not_laid_out_on_the_same_line(tmp_path):
    copy = tmp_path / "copy"
    (copy / "state").mkdir(parents=True)
    (copy / "state" / "ui-in.json").write_text("{}", encoding="utf-8")
    assert merge_ui.lay(str(copy), same_line=True) == "" and _intake(copy) is None
