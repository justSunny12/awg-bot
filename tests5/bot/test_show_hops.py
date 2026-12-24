"""Заходы в базу бота и коммиты на одно действие показа (`bot/show.py`, `bot/tidy.py`, `bot/issue.py`) — с
посредником учёта сообщений, как в работе: правка экрана, экран на месте живого меню, новое меню, `/start`, выдача
ключа и кода. Порядок для человека тот же: новое меню отправлено — прежнее удалено, одно живое меню; отметка
выданного ложится до того, как прежнее меню уходит из чата.

Цена ошибки: каждый заход — скачок в поток и обратно, каждый коммит — синхронизация диска; на медленном диске
хоста это задержка каждого нажатия. Отметка выданного после удаления прежнего меню — падение между ними оставило бы
ключ в чате мимо уборки.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.configs.model import Config
from awgbot.bot import issue, show, tidy
from awgbot.bot.lists import msgs
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav, open_store
from tests5.bot._chat import telegram
from tests5.bot._hops import Hops
from tests5.bot.devices._gen import VPN

CH = 7
HERE = Place(CH)
AT = 1_790_000_000
FAR = 1 << 40


def menu(label: str = "a") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, callback_data=label)]])


@pytest.fixture
def rig(tmp_path, monkeypatch):
    db = open_store(tmp_path / "ui")
    bot, tg = telegram()
    msgs.attach(bot, db, spawn=lambda job: job.close())
    yield db, bot, tg, Hops(db, monkeypatch)
    db.close()


def one_live(tg: Any, db: Any) -> None:
    assert tg.alive(CH) == [nav.live(db, HERE)]


# ── правка экрана ────────────────────────────────────────────────────────

async def test_an_edit_of_the_live_menu_reads_once_and_writes_nothing(rig):
    """Учёт посредника и показ — по одному заходу, оба без транзакции записи."""
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, "m", menu())
    hops.clear()
    await show.edit(tg.press(CH, mid), db, "next", menu("n"))
    assert len(hops.runs) == 2 and hops.writes() == 0
    assert tg.chats[CH][mid]["text"] == "next" and nav.live(db, HERE) == mid


async def test_an_edit_that_changes_nothing_does_not_go_to_the_base(rig):
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, "m", menu())
    hops.clear()
    await show.edit(tg.press(CH, mid), db, "m", menu())
    assert hops.runs == [] and tg.names().count("sendMessage") == 1


async def test_an_edit_takes_the_key_above_with_one_write(rig):
    db, bot, tg, hops = rig
    key = tg.post(CH, "vpn://DUMMY")
    content.add(db, HERE, key, issued=AT)
    step = await show.send_menu_to(bot, db, HERE, "step", menu())
    hops.clear()
    await show.edit(tg.press(CH, step), db, "next", menu("n"))
    assert len(hops.runs) == 2 and hops.writes() == 1
    assert not tg.has(CH, key) and content.issued(db, FAR) == []


async def test_a_screen_on_the_live_menu_reads_it_and_settles_it_in_one_more_go(rig):
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, "m", menu())
    typed = tg.says(CH)
    hops.clear()
    await show.show_parts(typed, db, "screen", menu("s"))
    assert len(hops.runs) == 3 and hops.writes() == 0, "живое меню, учёт посредника, учёт показа"
    assert tg.chats[CH][mid]["text"] == "screen"


async def test_forgetting_a_menu_that_is_not_live_is_one_read(rig):
    db, bot, tg, hops = rig
    await show.send_menu_to(bot, db, HERE, "m", menu())
    hops.clear()
    await tidy.forget_nav_if(db, HERE, [1, 2])
    assert len(hops.runs) == 1 and hops.writes() == 0 and nav.live(db, HERE) is not None


# ── новое меню и /start ──────────────────────────────────────────────────

async def test_a_new_menu_is_one_write_and_the_previous_goes_after_it(rig):
    db, bot, tg, hops = rig
    prev = await show.send_menu_to(bot, db, HERE, "m", menu())
    hops.clear()
    tg.calls.clear()
    new = await show.send_menu_to(bot, db, HERE, "n", menu("n"))
    assert len(hops.runs) == 2 and hops.writes() == 1, "новое меню и учёт прежнего; учёт посредника при удалении"
    assert tg.names() == ["sendMessage", "deleteMessage"] and not tg.has(CH, prev) and nav.live(db, HERE) == new
    one_live(tg, db)


async def test_start_goes_to_the_base_five_times_with_four_writes(rig):
    """`/start`, как его ведёт `handlers/home.on_start`: прошлые меню, служебные, главная."""
    db, bot, tg, hops = rig
    for i in range(3):
        await show.send_menu_to(bot, db, HERE, f"m{i}", menu(str(i)))
    await show.ask_tracked(tg.says(CH), db, "q")
    await show.content_finisher(tg.says(CH), db, "done", "admin")
    hops.clear()
    await tidy.purge_menus(bot, db, HERE)
    await tidy.cleanup_content(bot, db, HERE)
    main = await show.send_menu_to(bot, db, HERE, "main", menu("main"))
    assert len(hops.runs) == 5 and hops.writes() == 4
    assert tg.alive(CH) == [main] and nav.live(db, HERE) == main and content.pop(db, HERE) == []


async def test_start_over_a_clean_chat_writes_three_times(rig):
    db, bot, tg, hops = rig
    for i in range(2):
        await show.send_menu_to(bot, db, HERE, f"m{i}", menu(str(i)))
    hops.clear()
    await tidy.purge_menus(bot, db, HERE)
    await tidy.cleanup_content(bot, db, HERE)
    await show.send_menu_to(bot, db, HERE, "main", menu("main"))
    assert len(hops.runs) == 5 and hops.writes() == 3
    one_live(tg, db)


# ── выдача ───────────────────────────────────────────────────────────────

def _cfg() -> Config:
    return Config(device=3, conf="[Interface]\nPrivateKey = DUMMY\n", vpn=VPN)  # type: ignore[arg-type]


@pytest.mark.parametrize("finisher", [menu("exit"), None], ids=["exit", "bare"])
async def test_issuing_a_key_from_the_live_menu_is_one_write(rig, finisher):
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, "card", menu())
    press = tg.press(CH, mid)
    hops.clear()
    go, gone = await issue.vacate(press, db)
    assert (go, gone) == (True, mid)
    sent = await issue.send(press.message, db, _cfg(), "Phone", "link", finisher=finisher, gone=gone)
    assert hops.writes() == 1 and len(hops.runs) == 2, "учёт посредника при удалении нажатого и выдача"
    assert content.issued(db, FAR) == [(CH, sent.message_id)] and not tg.has(CH, mid)
    assert nav.live(db, HERE) == (sent.message_id if finisher is not None else None)


async def test_a_key_is_on_the_books_before_the_previous_menu_leaves(rig, monkeypatch):
    db, bot, tg, hops = rig
    prev = await show.send_menu_to(bot, db, HERE, "card", menu())
    seen: list[list[tuple[int, int]]] = []
    real = tg._deleteMessage

    def spy(m: Any) -> Any:
        seen.append(content.issued(db, FAR))
        return real(m)
    monkeypatch.setattr(tg, "_deleteMessage", spy)
    hops.clear()
    msg = tg.says(CH)
    key = await show.content_out(msg, db, lambda: msg.answer("DUMMY-key", reply_markup=menu("k")), issued=True)
    assert seen == [[(CH, key.message_id)]] and not tg.has(CH, prev)
    assert hops.writes() == 1 and nav.live(db, HERE) == key.message_id


async def test_an_invitation_code_is_one_write_before_the_previous_menu_leaves(rig, monkeypatch):
    db, bot, tg, hops = rig
    await show.send_menu_to(bot, db, HERE, "card", menu())
    seen: list[list[tuple[int, int]]] = []
    real = tg._deleteMessage

    def spy(m: Any) -> Any:
        seen.append(content.issued(db, FAR))
        return real(m)
    monkeypatch.setattr(tg, "_deleteMessage", spy)
    hops.clear()
    mid = await show.send_issued(bot, db, HERE, "code DUMMY", menu("c"))
    assert seen == [[(CH, mid)]] and hops.writes() == 1 and len(hops.runs) == 2
    assert nav.live(db, HERE) == mid and mid in nav.pop_history(db, HERE)
    one_live(tg, db)
