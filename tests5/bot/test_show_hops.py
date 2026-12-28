"""Заходы в базу бота и коммиты на одно действие показа (`bot/show.py`, `bot/tidy.py`, `bot/issue.py`) — с
посредником учёта сообщений, как в работе: правка экрана, экран на месте живого меню, новое меню, `/start`,
приглашение к вводу, выдача ключа и кода. Порядок для человека тот же: новое меню отправлено — прежнее удалено, одно живое меню; отметка
выданного ложится до того, как прежнее меню уходит из чата.

Цена ошибки: каждый заход — скачок в поток и обратно, каждый коммит — синхронизация диска; на медленном диске
хоста это задержка каждого нажатия. Отметка выданного после удаления прежнего меню — падение между ними оставило бы
ключ в чате мимо уборки.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.agent.configs.model import Config
from awgbot.bot import issue, show, tidy
from awgbot.bot.lists import msgs
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav, open_store
from awgbot.render.textfmt import rich
from tests5.bot._chat import BOT_ID, finish, service, telegram
from tests5.bot._hops import Hops
from tests5.bot.devices._gen import VPN

CH = 7
HERE = Place(CH)
AT = 1_790_000_000
FAR = 1 << 40


def page(text: str) -> str:
    """Богатый экран: кнопка — в самом тексте."""
    return rich.para(text) + rich.row(rich.button(text, "x:" + text))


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
    await tidy.forget_nav_if(db, HERE, 1, 2)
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


async def test_start_goes_to_the_base_four_times_with_three_writes(rig):
    """`/start`, как его ведёт `handlers/home.on_start`: прошлые меню, служебные, главная."""
    db, bot, tg, hops = rig
    for i in range(3):
        await show.send_menu_to(bot, db, HERE, f"m{i}", menu(str(i)))
    await service(tg, db, CH)
    await finish(tg, db, CH, "done", menu("fin"))
    hops.clear()
    await tidy.start_over(bot, db, HERE)
    main = await show.send_menu_to(bot, db, HERE, "main", menu("main"))
    assert len(hops.runs) == 4 and hops.writes() == 3
    assert tg.alive(CH) == [main] and nav.live(db, HERE) == main and content.pop(db, HERE) == []


async def test_start_over_a_clean_chat_writes_three_times(rig):
    db, bot, tg, hops = rig
    for i in range(2):
        await show.send_menu_to(bot, db, HERE, f"m{i}", menu(str(i)))
    hops.clear()
    await tidy.start_over(bot, db, HERE)
    await show.send_menu_to(bot, db, HERE, "main", menu("main"))
    assert len(hops.runs) == 4 and hops.writes() == 3
    one_live(tg, db)


async def test_start_over_rich_menus_writes_five_times(rig):
    """Экраны раздела — богатые: к трём записям показа — учёт посредника при удалении прежней главной и отправке новой."""
    db, bot, tg, hops = rig
    await show.send_menu_to(bot, db, HERE, page("a"), None)
    await service(tg, db, CH)
    hops.clear()
    await tidy.start_over(bot, db, HERE)
    main = await show.send_menu_to(bot, db, HERE, page("main"), None)
    assert len(hops.runs) == 5 and hops.writes() == 5
    assert list(tg.chats[CH]) == [main] and tg.alive(CH) == [main] == [nav.live(db, HERE)]


async def test_start_keeps_the_key_on_the_books_until_the_menus_have_left(rig, monkeypatch):
    """Сбой посреди удаления меню: ключ и живое меню ещё на учёте — их уберёт следующий `/start`. Удаляется ключ уже
    снятым с учёта, вместе с указателем на ушедшее меню."""
    db, bot, tg, hops = rig
    await show.send_menu_to(bot, db, HERE, "old", menu())
    live = await show.send_menu_to(bot, db, HERE, "m", menu("m"))
    key = tg.post(CH, "vpn://DUMMY")
    content.add(db, HERE, key, issued=AT)
    seen: list[tuple[str, int | None, list[tuple[int, int]]]] = []
    for name in ("_deleteMessage", "_deleteMessages"):
        def spy(m: Any, name: str = name, real: Any = getattr(tg, name)) -> Any:
            seen.append((name, nav.live(db, HERE), content.issued(db, FAR)))
            return real(m)
        monkeypatch.setattr(tg, name, spy)
    await tidy.start_over(bot, db, HERE)
    held = [(CH, key)]
    assert seen == [("_deleteMessages", live, held), ("_deleteMessage", live, held), ("_deleteMessages", None, [])]
    assert tg.chats[CH] == {}


# ── приглашение к вводу ──────────────────────────────────────────────────

ASK = (rich.para("prompt"),)
HOST = (rich.para("host"), None)


def state() -> FSMContext:
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=BOT_ID, chat_id=CH, user_id=CH))


async def ask(tg: Any, db: Any, mid: int) -> None:
    await show.ask_over(tg.press(CH, mid), db, state(), ASK, "dev", 5, {}, HOST)


def booked(db: Any) -> list[int]:
    """Служебные чата, кроме выданного: приглашение к вводу и ввод человека."""
    with db.read() as cur:
        return [int(r[0]) for r in cur.execute("SELECT message_id FROM ui_content WHERE issued = 0 ORDER BY rowid")]


async def test_a_prompt_over_the_live_menu_is_three_goes_and_two_writes(rig):
    """Живое меню, учёт посредника, учёт правки — вместе с отметкой приглашения."""
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, page("card"), None)
    hops.clear()
    await ask(tg, db, mid)
    assert hops.runs == ["live", "put", "edited"] and hops.writes() == 2
    assert booked(db) == [mid] == [nav.live(db, HERE)] and list(tg.chats[CH]) == [mid]


async def test_a_prompt_that_takes_the_key_above_away_is_two_writes_too(rig):
    db, bot, tg, hops = rig
    key = tg.post(CH, "vpn://DUMMY")
    content.add(db, HERE, key, issued=AT)
    mid = await show.send_menu_to(bot, db, HERE, page("step"), None, same=True)
    hops.clear()
    await ask(tg, db, mid)
    assert len(hops.runs) == 3 and hops.writes() == 2
    assert booked(db) == [mid] and content.issued(db, FAR) == [] and list(tg.chats[CH]) == [mid]


async def test_the_same_prompt_pressed_again_writes_nothing_and_stays_on_the_books(rig):
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, page("card"), None)
    await ask(tg, db, mid)
    hops.clear()
    await ask(tg, db, mid)
    assert len(hops.runs) == 2 and hops.writes() == 0 and booked(db) == [mid]


async def test_a_prompt_already_on_the_screen_but_off_the_books_goes_back_on_them(rig):
    """Правка прошла, а запись учёта — нет (процесс погиб между ними): повторное нажатие — «без изменений», и
    приглашение встаёт на учёт."""
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, page("card"), None)
    await ask(tg, db, mid)
    content.remove(db, CH, mid)
    await ask(tg, db, mid)
    assert booked(db) == [mid]


async def test_a_prompt_from_a_note_is_on_the_books_before_the_previous_menu_leaves(rig, monkeypatch):
    db, bot, tg, hops = rig
    prev = await show.send_menu_to(bot, db, HERE, "m", menu())
    note = tg.post(CH, "note", menu("n"))
    seen: list[list[int]] = []
    real = tg._deleteMessage

    def spy(m: Any) -> Any:
        seen.append(booked(db))
        return real(m)
    monkeypatch.setattr(tg, "_deleteMessage", spy)
    hops.clear()
    await ask(tg, db, note)
    new = nav.live(db, HERE)
    assert hops.runs == ["live", "put", "turn", "forget"] and hops.writes() == 2
    assert new not in (prev, note) and seen == [[new]] and booked(db) == [new]
    assert tg.has(CH, note) and not tg.has(CH, prev)


async def test_a_prompt_sent_anew_after_a_refused_edit_is_the_one_on_the_books(rig):
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, page("card"), None)
    press = tg.press(CH, mid)
    del tg.chats[CH][mid]
    await show.ask_over(press, db, state(), ASK, "dev", 5, {}, HOST)
    new = nav.live(db, HERE)
    assert new != mid and booked(db) == [new] and list(tg.chats[CH]) == [new]


@pytest.mark.parametrize("lost", [False, True], ids=["in-place", "anew"])
async def test_the_next_prompt_after_an_input_stands_on_the_books_with_its_screen(rig, lost):
    """Живое меню, уборка ввода, живое меню перед показом, учёт посредника, учёт показа — вместе с отметкой
    приглашения; сообщения нет — приглашение новым, и на учёте оно."""
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, page("card"), None)
    await ask(tg, db, mid)
    typed = tg.says(CH, "5")
    await show.keep_input(db, typed)
    if lost:
        del tg.chats[CH][mid]
    hops.clear()
    await show.ask_typed(typed, db, "dev", 5, (rich.para("next"),), {}, host=HOST)
    live = nav.live(db, HERE)
    assert (live == mid) is not lost and booked(db) == [live] and list(tg.chats[CH]) == [live]
    if not lost:
        assert hops.runs == ["live", "take_held", "live", "put", "leave"] and hops.writes() == 3


async def test_a_step_that_is_not_an_input_stays_off_the_books(rig):
    db, bot, tg, hops = rig
    mid = await show.send_menu_to(bot, db, HERE, page("card"), None)
    await show.over(tg.press(CH, mid), db, "dev", 5, ASK, {}, HOST)
    assert booked(db) == []
    await ask(tg, db, mid)
    await show.over_typed(tg.says(CH), db, "dev", 5, (rich.para("pick"),), {}, HOST)
    assert booked(db) == [] and nav.live(db, HERE) == mid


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
