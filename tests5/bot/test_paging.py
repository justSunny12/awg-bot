"""Листание длинных списков (`bot/paging.py`, `keyboards/common.py`, `ui.paged`): правило «не больше десяти
рядов кнопок на экране», упаковка `PageCB` в 64 байта и маршрутизатор листания, который запоминает страницу и
заново отдаёт диспетчеру колбэк экрана.

Цена ошибки: экран, переросший десять рядов, — ровно то, от чего правило вводили; элемент, до которого
листанием не дойти, — профиль или адрес, который нельзя открыть или убрать; кнопка, чья упаковка переросла
64 байта, роняет построение всего экрана; кнопка листания, которую не поймал маршрутизатор, — «кнопка
устарела» вместо второй страницы.
"""
from __future__ import annotations

from typing import Any

import pytest
from aiogram import Dispatcher, F, Router
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery

from awgbot.bot import paging, routers, ui
from awgbot.bot.callbacks import Menu, PageCB
from awgbot.bot.keyboards import common as kbm
from awgbot.bot.place import Place
from awgbot.render import chat
from tests5.bot._agent import sockdir  # noqa: F401 — фикстура
from tests5.bot._chat import telegram
from tests5.bot._entry import entry

MAX = kbm.MAX_ROWS
CHAT = 424242


@pytest.fixture(autouse=True)
def _fresh_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(paging, "_pages", {})


# ── page_slice ──────────────────────────────────────────────────────────────

def _walk(n: int, static: int) -> tuple[list[str], list[tuple[list[tuple[int, str]], int, bool, bool]]]:
    items = [f"e{i}" for i in range(n)]
    out, page = [], 0
    while True:
        chunk, page, prev, nxt = kbm.page_slice(items, page, static)
        out.append((chunk, page, prev, nxt))
        if not nxt:
            return items, out
        page += 1
        assert page < 1000, "листание не кончается"


SIZES = {"empty": lambda st: 0, "fits": lambda st: MAX - st, "one_over": lambda st: MAX - st + 1,
         "two_pages": lambda st: 2 * (MAX - st - 1), "two_pages_and_one": lambda st: 2 * (MAX - st - 1) + 1}


@pytest.mark.parametrize("static", range(0, 8))
@pytest.mark.parametrize("size", sorted(SIZES))
def test_every_page_fits_ten_rows_and_the_pages_cover_the_whole_list(static, size):
    """«Постоянные + элементы + ряд листания» ни на одной странице не больше десяти; листанием доступен каждый
    элемент ровно один раз, с номером по полному списку — по нему удаляют и переключают."""
    items, walked = _walk(SIZES[size](static), static)
    seen = []
    for chunk, page, prev, nxt in walked:
        assert static + len(chunk) + int(prev or nxt) <= MAX, (static, page)
        seen += chunk
    assert seen == list(enumerate(items))


def test_a_list_that_fits_has_no_pages():
    items = list(range(MAX - 3))
    assert kbm.page_slice(items, 0, static=3) == (list(enumerate(items)), 0, False, False)
    assert kbm.page_slice([], 5, static=3) == ([], 0, False, False)


def test_one_over_the_room_turns_on_paging_with_one_row_for_the_arrows():
    items = list(range(MAX - 3 + 1))
    chunk, page, prev, nxt = kbm.page_slice(items, 0, static=3)
    assert (page, prev, nxt) == (0, False, True) and len(chunk) == MAX - 3 - 1
    chunk, page, prev, nxt = kbm.page_slice(items, 1, static=3)
    assert (page, prev, nxt) == (1, True, False)
    assert [i for i, _ in chunk] == list(range(MAX - 3 - 1, len(items)))


@pytest.mark.parametrize("asked", [3, 50, 10 ** 6])
def test_a_page_past_the_end_falls_back_to_the_last_one(asked):
    items = list(range(20))
    chunk, page, prev, nxt = kbm.page_slice(items, asked, static=1)
    last = kbm.page_slice(items, 10 ** 9, static=1)
    assert page == last[1] and chunk == last[0] and chunk
    assert prev is True and nxt is False


@pytest.mark.parametrize("asked", [-1, -100, None])
def test_a_negative_or_missing_page_is_the_first(asked):
    chunk, page, prev, nxt = kbm.page_slice(list(range(20)), asked, static=1)
    assert page == 0 and prev is False and nxt is True and chunk[0] == (0, 0)


def test_static_rows_beyond_ten_still_leave_one_item_per_page():
    chunk, _, _, nxt = kbm.page_slice(list(range(5)), 0, static=12)
    assert len(chunk) == 1 and nxt


# ── page_nav и ui.paged ─────────────────────────────────────────────────────

def test_page_nav_draws_arrows_that_point_to_the_neighbour_pages():
    back = Menu(action="clients").pack()
    buttons = kbm.page_nav("clients", 7, 3, True, True, back)
    assert [b.text for b in buttons] == [chat.PREV_PAGE, chat.NEXT_PAGE]
    prev, nxt = (PageCB.unpack(b.callback_data or "") for b in buttons)
    assert (prev.screen, prev.ref, prev.page, prev.back) == ("clients", 7, 2, back)
    assert (nxt.screen, nxt.ref, nxt.page, nxt.back) == ("clients", 7, 4, back)


def test_page_nav_without_neighbours_draws_nothing():
    assert kbm.page_nav("clients", 0, 0, False, False, "m:clients") == []
    assert [b.text for b in kbm.page_nav("clients", 0, 0, False, True, "m:clients")] == [chat.NEXT_PAGE]


def _screen(n: int, page: int, static: int = 2) -> list[list[ui.Button]]:
    """Подставной экран: static постоянных рядов и список по кнопке на запись."""
    items = [f"u{i:04d}" for i in range(n)]
    listed = ui.paged(items, page, static=static, screen="clients", ref=9_999_999,
                      back=Menu(action="clients").pack(), button=lambda i, x: (x, f"m:open:{i}"))
    return [*listed, [("add", "m:add")], [("menu", "m:main")]]


@pytest.mark.parametrize("n", [0, 7, 8, 9, 23])
def test_a_paged_screen_keeps_ten_rows_and_reaches_every_item_by_its_own_arrows(n):
    page, found, turns = 0, [], 0
    while True:
        markup = ui.rows(*_screen(n, page))
        assert len(markup.inline_keyboard) <= MAX, (n, page)
        buttons = [b for row in markup.inline_keyboard for b in row]
        found += [(b.text, b.callback_data) for b in buttons if b.text.startswith("u")]
        nxt = [b for b in buttons if b.text == chat.NEXT_PAGE]
        if not nxt:
            break
        page = PageCB.unpack(nxt[0].callback_data or "").page
        turns += 1
        assert turns < 100
    assert found == [(f"u{i:04d}", f"m:open:{i}") for i in range(n)], "индексы — не по полному списку"


def test_a_long_list_fills_the_page_up_to_exactly_ten_rows():
    for page in (0, 1):
        assert len(ui.rows(*_screen(23, page)).inline_keyboard) == MAX


def test_the_page_button_fits_64_bytes_with_a_long_back_and_a_three_digit_page():
    markup = ui.rows(*_screen(1500, 10 ** 6))
    data = [b.callback_data or "" for row in markup.inline_keyboard for b in row if b.text == chat.PREV_PAGE]
    assert data and all(len(d.encode()) <= 64 for d in data), data
    assert PageCB.unpack(data[0]).page >= 100


def test_an_oversized_page_button_fails_loudly_at_packing():
    with pytest.raises(ValueError, match="too long"):
        PageCB(screen="pick", ref=9_999_999, page=100, back="x" * 64).pack()


def test_entry_tag_is_short_and_follows_the_text():
    assert len(kbm.entry_tag("a.example")) == 8
    assert kbm.entry_tag("a.example") == kbm.entry_tag("a.example") != kbm.entry_tag("b.example")


# ── маршрутизатор листания ──────────────────────────────────────────────────

def _dispatcher(answers: bool = False) -> tuple[Dispatcher, list[tuple[int, int]]]:
    """Диспетчер с настоящим маршрутизатором листания и подставным экраном «clients», который перерисовывает
    своё сообщение с запомненной страницы."""
    drawn: list[tuple[int, int]] = []
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(paging.make_router())
    screen = Router(name="screen")

    @screen.callback_query(Menu.filter(F.action == "clients"))
    async def clients(cb: CallbackQuery) -> None:
        assert cb.message is not None
        page = paging.page_of(Place(cb.message.chat.id), "clients", 5)
        drawn.append((cb.message.chat.id, page))
        await cb.message.edit_text(f"page {page}")                  # type: ignore[union-attr]
        if answers:
            await cb.answer()

    dp.include_router(screen)
    return dp, drawn


async def test_turning_the_page_remembers_it_and_redraws_the_screen_with_its_own_handler():
    """Страница запоминается до перерисовки: экран рисуется своим же обработчиком уже с новой страницы."""
    bot, tg = telegram()
    dp, drawn = _dispatcher()
    mid = tg.post(CHAT, "page 0")
    back = Menu(action="clients").pack()
    await dp.feed_update(bot, tg.update(CHAT, mid, PageCB(screen="clients", ref=5, page=2, back=back).pack()))
    assert drawn == [(CHAT, 2)]
    assert tg.chats[CHAT][mid]["text"] == "page 2"
    assert len(tg.toasts) == 1, "нажатие подтверждено не один раз"


async def test_the_page_is_kept_per_chat_screen_and_ref():
    bot, tg = telegram()
    dp, _ = _dispatcher()
    mid = tg.post(CHAT)
    await dp.feed_update(bot, tg.update(CHAT, mid, PageCB(screen="clients", ref=5, page=3).pack()))
    assert paging.page_of(Place(CHAT), "clients", 5) == 3
    assert paging.page_of(Place(CHAT + 1), "clients", 5) == 0, "страница одного чата досталась другому"
    assert paging.page_of(Place(CHAT), "clients", 6) == 0, "страница профиля 5 досталась профилю 6"
    assert paging.page_of(Place(CHAT), "devices", 5) == 0


async def test_a_page_button_without_a_screen_only_remembers_the_page():
    bot, tg = telegram()
    dp, drawn = _dispatcher()
    mid = tg.post(CHAT)
    await dp.feed_update(bot, tg.update(CHAT, mid, PageCB(screen="clients", ref=5, page=3).pack()))
    assert drawn == [] and paging.page_of(Place(CHAT), "clients", 5) == 3
    assert tg.names() == ["answerCallbackQuery"]


async def test_a_screen_that_answered_itself_is_not_answered_twice():
    """Экран ответил на нажатие сам: второй ответ листания Telegram отвергает — отказ молчит, ответ один."""
    bot, tg = telegram()
    dp, drawn = _dispatcher(answers=True)
    mid = tg.post(CHAT)
    tg.fail["answerCallbackQuery"] = []

    real = tg._answerCallbackQuery

    def once(m: Any) -> bool:
        tg.fail["answerCallbackQuery"].append("Bad Request: query is too old and response timeout expired")
        return real(m)

    tg._answerCallbackQuery = once                                    # type: ignore[method-assign]
    back = Menu(action="clients").pack()
    await dp.feed_update(bot, tg.update(CHAT, mid, PageCB(screen="clients", ref=5, page=1, back=back).pack()))
    assert drawn == [(CHAT, 1)] and len(tg.toasts) == 1


async def test_forward_from_the_last_page_stays_on_the_last():
    """«Вперёд» с последней страницы (страница из прежнего показа) — экран сам зажимает номер к последней."""
    bot, tg = telegram()
    dp, drawn = _dispatcher()
    mid = tg.post(CHAT)
    back = Menu(action="clients").pack()
    await dp.feed_update(bot, tg.update(CHAT, mid, PageCB(screen="clients", ref=5, page=40, back=back).pack()))
    items = list(range(20))
    _, cur, _, nxt = kbm.page_slice(items, drawn[-1][1], static=2)
    assert cur == kbm.page_slice(items, 10 ** 9, static=2)[1] and not nxt


def test_page_memory_of_an_unknown_chat_or_list_is_the_first():
    """Перезапуск теряет страницы: незнакомый чат, список, параметр или None вместо чата — первая страница."""
    paging.remember(Place(CHAT), "clidevs", 5, 3)
    assert paging.page_of(Place(CHAT), "clidevs", 5) == 3
    assert paging.page_of(None, "clidevs", 5) == 0
    paging.remember(Place(CHAT), "clients", 0, -4)
    assert paging.page_of(Place(CHAT), "clients") == 0, "отрицательная страница запомнена как есть"
    paging.forget(Place(CHAT), "clidevs", 5)
    assert paging.page_of(Place(CHAT), "clidevs", 5) == 0 and paging._pages == {(Place(CHAT), "clients", 0): 0}
    paging.forget(Place(CHAT), "nothing", 777)
    assert (Place(CHAT), "nothing", 777) not in paging._pages, "сброс завёл запись"


async def test_the_role_dispatcher_turns_pages_before_the_stale_button(sockdir):
    """В диспетчере роли листание стоит первым: кнопку листания не перехватывает «кнопка устарела»; колбэк экрана
    уходит диспетчеру заново и проходит вход второй раз — права из его кэша, без второго вопроса агенту."""
    async with entry(sockdir) as s:
        dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main,
                                     gate=s.gate)
        assert [r.name for r in dp.sub_routers][:3] == ["paging", "lists", "hide"]
        await dp.feed_update(s.bot, s.presses(7, PageCB(screen="clients", page=2).pack(), mid=601))
        assert paging.page_of(Place(7), "clients") == 2 and s.main == []
        await dp.feed_update(s.bot, s.presses(7, PageCB(screen="clients", page=3, back="m:legacy:1").pack(), mid=602))
        assert paging.page_of(Place(7), "clients") == 3
        assert len(s.main) == 1, "колбэк экрана не дошёл до диспетчера заново"
        assert s.whoami_calls() == 1
