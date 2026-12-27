"""Экран снимка списка (`bot/lists/snap.py`, `router.py`): страницы в тексте, листание по кругу, нажатие `ListCB`, вход
по ссылке `/start list-snap-…`. Хранилище — на временной базе; Telegram — подставной с памятью чатов; часы — переданные.

Свойства: до двенадцати строк — одна страница без листания, больше — по десять с листанием по кругу; длинные строки
делят страницу по высоте экрана телефона; строка в 4096 знаков не роняет экран и страница не длиннее сообщения;
каждая строка — ровно на одной странице; номер страницы за концом зажимается; нажатие рисует страницу из памяти на
месте сообщения, прежний вид и чужая роль — пустой ответ; ссылка без «-n» — на месте живого меню с первой страницы, с
«-n» — новым сообщением, вид без снимка — `False` и команда убрана.

Цена ошибки: страница, переросшая 4096 знаков, — отказ Bot API, и список не открывается вовсе; строка, потерянная
на стыке страниц, — адрес, которого человек не увидит; экран выше телефона прячет панель; экран из уведомления
правит меню где-то выше; снимок виден тому, у кого панели нет.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest

from awgbot.bot import paging, ui
from awgbot.bot.callbacks import ListCB, PageCB
from awgbot.bot.lists import page as pages
from awgbot.bot.lists import router as lists_router
from awgbot.bot.lists import snap, snapshot
from awgbot.bot.place import Place
from awgbot.bot.store import nav, open_store
from awgbot.render import links
from awgbot.render.clock import Clock
from awgbot.render.lists import page_label
from tests5.bot._chat import telegram

UTC3 = timezone(timedelta(hours=3))
NOW = datetime(2026, 11, 5, 14, 5, tzinfo=UTC3)
CLOCK = Clock(tz=UTC3, now=NOW)
CH = 7


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(paging, "_pages", {})


def keep(db, rows, back: str = "") -> str:
    param = snapshot.keep(db, "alpha_bot", CH, "📋 Rows", list(rows), back, now=NOW, tz=UTC3)
    link = links.parse(param)
    assert link is not None
    return link.key


def numbered(n: int, width: int = 1) -> list[str]:
    return [f"r{i:03d}" + "x" * max(0, width - 4) for i in range(n)]


async def page_of(db, key: str, page: int = 0, role: str = "client") -> str:
    got = await snap.render(key, role=role, place=Place(CH), db=db, clock=CLOCK, page=page)
    assert got is not None
    return got[0]


def shown(text: str) -> list[str]:
    # ключ снимка случаен и стоит в данных кнопок листания: «r123» бывает и в нём — считается только видимое
    return re.findall(r"r\d{3}x*", re.sub(r"<[^>]+>", " ", text))


def turns(text: str) -> list[PageCB]:
    return [PageCB.unpack(d) for d in re.findall(r'data="(pg\|[^"]+)"', text)]


async def all_pages(db, key: str) -> list[str]:
    first = await page_of(db, key)
    total = max([p.page for p in turns(first)], default=0) + 1
    return [await page_of(db, key, p) for p in range(total)]


# ── страницы ────────────────────────────────────────────────────────────────

async def test_twelve_rows_are_one_page_without_turns(db):
    text = await page_of(db, keep(db, numbered(paging.WHOLE)))
    assert shown(text) == numbered(paging.WHOLE) and turns(text) == [] and page_label(0, 2)[:4] not in text


async def test_more_rows_go_by_ten_and_turn_round(db):
    key = keep(db, numbered(paging.WHOLE + 1))
    first, second = await page_of(db, key), await page_of(db, key, 1)
    assert shown(first) == numbered(paging.ROWS) and shown(second) == numbered(paging.WHOLE + 1)[paging.ROWS:]
    assert page_label(0, 2) in first and page_label(1, 2) in second
    assert sorted(p.page for p in turns(second)) == [0, 0], "листание по кругу: с последней — на первую"
    assert [ListCB.unpack(p.back) for p in turns(first)] == [ListCB(kind="snap", key=key)] * 2
    assert all(p.screen == snap.SCREEN for p in turns(first))


async def test_every_row_is_on_exactly_one_page(db):
    rows = numbered(47)
    texts = await all_pages(db, keep(db, rows))
    assert [r for t in texts for r in shown(t)] == rows


async def test_tall_rows_split_the_page_by_the_height_of_the_phone_screen(db):
    # 110 знаков — три строки абзаца телефона; строкам страницы с листанием остаётся 16 − путь − шапка − листание = 13
    rows = numbered(20, 110)
    first = await page_of(db, keep(db, rows))
    assert len(shown(first)) == 4


async def test_a_row_of_4096_characters_does_not_break_the_screen(db):
    rows = ["до", "y" * 4096, "после"]
    texts = await all_pages(db, keep(db, rows))
    flat = "".join(texts)
    assert "до" in flat and "после" in flat and "…" in flat
    assert all(pages.visible(t) <= 4096 for t in texts)


async def test_a_page_past_the_end_is_the_last_page(db):
    key = keep(db, numbered(25))
    assert await page_of(db, key, 99) == await page_of(db, key, 2)


# ── нажатие и ссылка ────────────────────────────────────────────────────────

async def test_a_list_press_draws_the_page_from_memory_in_place_and_makes_it_the_live_menu(db):
    bot, tg = telegram()
    key = keep(db, numbered(25))
    old = tg.post(CH, "old", ui.rows(("a", "a")))
    await db.run(nav.touch, Place(CH), old)
    mid = tg.post(CH, "src", ui.rows(("b", "b")))
    paging.remember(Place(CH), snap.SCREEN, 0, 1)
    data = ListCB(kind="snap", key=key).pack()
    await lists_router.list_screen(tg.press(CH, mid, data), ListCB.unpack(data), db=db, role="admin", clock=CLOCK)
    assert page_label(1, 3) in tg.chats[CH][mid]["text"]
    assert await db.run(nav.live, Place(CH)) == mid and tg.alive(CH) == [mid]
    assert tg.names()[-1] == "answerCallbackQuery"


@pytest.mark.parametrize("kind, role", [("gwnets", "admin"), ("snap", "activation"), ("snap", "")])
async def test_a_press_of_a_former_kind_or_of_a_role_without_a_panel_is_answered_empty(db, kind, role):
    bot, tg = telegram()
    key = keep(db, numbered(3))
    mid = tg.post(CH, "src", ui.rows(("b", "b")))
    data = ListCB(kind=kind, key=key).pack()
    await lists_router.list_screen(tg.press(CH, mid, data), ListCB.unpack(data), db=db, role=role, clock=CLOCK)
    assert tg.names() == ["answerCallbackQuery"] and tg.chats[CH][mid]["text"] == "src"


async def test_open_link_without_the_mark_draws_in_place_of_the_live_menu_from_the_first_page(db):
    bot, tg = telegram()
    key = keep(db, numbered(25))
    live = tg.post(CH, "menu", ui.rows(("a", "a")))
    await db.run(nav.touch, Place(CH), live)
    paging.remember(Place(CH), snap.SCREEN, 0, 1)
    cmd = tg.says(CH, f"/start list-snap-{key}")
    assert await snap.open_link(cmd, db, links.Link(kind="snap", key=key), role="admin", clock=CLOCK) is True
    assert not tg.has(CH, cmd.message_id)
    assert page_label(0, 3) in tg.chats[CH][live]["text"] and await db.run(nav.live, Place(CH)) == live
    assert paging.page_of(Place(CH), snap.SCREEN) == 0


async def test_open_link_with_the_mark_sends_a_new_message_below(db):
    bot, tg = telegram()
    key = keep(db, numbered(3))
    live = tg.post(CH, "menu", ui.rows(("a", "a")))
    await db.run(nav.touch, Place(CH), live)
    cmd = tg.says(CH, f"/start list-snap-{key}-n")
    assert await snap.open_link(cmd, db, links.Link(kind="snap", key=key, new=True), role="invited", clock=CLOCK)
    fresh = await db.run(nav.live, Place(CH))
    assert fresh not in (None, live) and not tg.has(CH, live)
    assert tg.alive(CH) == [fresh], "прежнее меню не ушло"


@pytest.mark.parametrize("kind, role", [("gwnets", "admin"), ("snap", "activation")])
async def test_open_link_of_a_kind_the_viewer_lacks_is_false_and_the_command_is_gone(db, kind, role):
    bot, tg = telegram()
    cmd = tg.says(CH, f"/start list-{kind}")
    assert await snap.open_link(cmd, db, links.Link(kind=kind), role=role, clock=CLOCK) is False
    assert not tg.has(CH, cmd.message_id) and tg.names() == ["deleteMessage"]
