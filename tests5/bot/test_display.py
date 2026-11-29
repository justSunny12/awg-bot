"""Показ профиля бота (`bot/display.py`): имя и описания из файла показа, отпечаток в хранилище — совпал, ни
одного запроса к Bot API; изменилось одно поле — правится только оно, меню команд ставится заново одной
командой; отказ сети — старт дальше, отпечаток не записан. Каталог настроек — тот же, что у установщика.

Цена ошибки: запросы на каждом старте упираются в ограничение частоты `setMyName`; записанный при отказе
отпечаток оставил бы профиль непоказанным до новой версии; чужой каталог — файл показа не читается никогда.
"""
from __future__ import annotations

import re
from pathlib import Path

from aiogram import Bot
from aiogram.methods import SetMyCommands

from awgbot.bot import display
from awgbot.bot.store import meta, open_store
from tests5.kit.arch import ROOT
from tests5.kit.tg import Tg, net, ok

SHOWN = display.Shown(name="Alpha", description="Long words", short="Short words")


def _tg(name: str = "Alpha", description: str = "Long words", short: str = "Short words") -> Tg:
    return Tg().on("getMyName", ok({"name": name})).on("getMyDescription", ok({"description": description})) \
        .on("getMyShortDescription", ok({"short_description": short})).on("setMyName", ok(True)) \
        .on("setMyDescription", ok(True)).on("setMyShortDescription", ok(True)) \
        .on("deleteMyCommands", ok(True)).on("setMyCommands", ok(True))


def _bot(tg: Tg) -> Bot:
    return Bot("4242:" + "DUMMY" * 5, session=tg)


def _sets(tg: Tg) -> list[str]:
    return [n for n in tg.names() if n.startswith("setMy") and n != "setMyCommands"]


async def test_a_matching_print_costs_no_request(tmp_path):
    db = open_store(tmp_path)
    tg = _tg(name="Old")
    try:
        assert await display.show(_bot(tg), db, SHOWN, "5.0.0") is True
        tg.sent.clear()
        assert await display.show(_bot(tg), db, SHOWN, "5.0.0") is False
        assert tg.sent == [], "отпечаток совпал — ни одного запроса"
    finally:
        db.close()


async def test_a_changed_name_sets_only_the_name_and_the_one_menu_command(tmp_path):
    db = open_store(tmp_path)
    tg = _tg(name="Old")
    try:
        assert await display.show(_bot(tg), db, SHOWN, "5.0.0") is True
        assert _sets(tg) == ["setMyName"] and tg.sent[tg.names().index("setMyName")].name == "Alpha"
        assert tg.names()[-2:] == ["deleteMyCommands", "setMyCommands"]
        menu = tg.sent[-1]
        assert isinstance(menu, SetMyCommands) and [c.command for c in menu.commands] == [display.MENU]
        assert meta.display_print(db) == display.fingerprint(SHOWN, "5.0.0")
    finally:
        db.close()


async def test_a_new_version_shows_the_profile_again(tmp_path):
    db = open_store(tmp_path)
    tg = _tg()
    try:
        await display.show(_bot(tg), db, SHOWN, "5.0.0")
        tg.sent.clear()
        assert await display.show(_bot(tg), db, SHOWN, "5.0.1") is True
        assert _sets(tg) == [] and "setMyCommands" in tg.names(), "поля те же — правится только меню команд"
    finally:
        db.close()


async def test_a_network_failure_does_not_stop_the_start_and_writes_no_print(tmp_path):
    db = open_store(tmp_path)
    tg = _tg().reset("getMyName").on("getMyName", net(connect=True))
    try:
        assert await display.show(_bot(tg), db, SHOWN, "5.0.0") is False
        assert meta.display_print(db) is None, "при отказе отпечаток не пишется — следующий старт повторит"
    finally:
        db.close()


async def test_empty_fields_are_not_touched(tmp_path):
    db = open_store(tmp_path)
    tg = _tg()
    try:
        assert await display.show(_bot(tg), db, display.Shown(), "5.0.0") is True
        assert tg.names() == ["deleteMyCommands", "setMyCommands"]
    finally:
        db.close()


def test_the_display_file_is_read_and_a_broken_or_missing_one_gives_nothing(tmp_path):
    assert display.read(tmp_path) == display.Shown()
    (tmp_path / display.FILE).write_text('bot_identity:\n  name: "Alpha"\n  description: "Long"\n'
                                         '  short_description: "Short"\n', encoding="utf-8")
    assert display.read(tmp_path) == display.Shown(name="Alpha", description="Long", short="Short")
    (tmp_path / display.FILE).write_text("bot_identity: [\n", encoding="utf-8")
    assert display.read(tmp_path) == display.Shown()
    (tmp_path / display.FILE).write_text("bot_identity:\n  name: 7\n", encoding="utf-8")
    assert display.read(tmp_path) == display.Shown()


def test_the_shipped_display_file_is_read():
    shown = display.read(ROOT / "conf" / "bot")
    assert shown.name and shown.description and shown.short


def test_the_conf_dir_is_the_installer_bot_conf():
    text = (ROOT / "awg-bot.sh").read_text(encoding="utf-8")
    etc = re.search(r'^ETC_DIR="([^"]+)"', text, re.M)
    conf = re.search(r'^BOT_CONF="\$ETC_DIR(/[^"]+)"', text, re.M)
    assert etc and conf, "в awg-bot.sh нет ETC_DIR или BOT_CONF"
    assert display.CONF_DIR == Path(etc.group(1) + conf.group(1))
