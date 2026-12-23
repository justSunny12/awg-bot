"""Экран «весь список» (`bot/lists`): реестр видов, страницы с подписями групп и якорями, нажатие `ListCB`,
вход по ссылке `/start list-…`. Виды — подставные; Telegram — подставной с памятью чатов; хранилище — на
временной базе.

Свойства: страница продолжения повторяет подпись группы; подпись последней строкой страницы уходит на
следующую; якорь открывает страницу своей группы и запоминается, якорь вне групп — страница из памяти; пустой
вид — его текст пустого и «назад»; шапка — число, «стр. k из m», «сейчас» только у живого вида с меткой, «от …»
у снимка; вид другой установки или чужой роли — `ListCB` отвечает пусто, `open_link` — `False`; ссылка с «-n» —
новым сообщением, без неё — на месте живого меню; второй вид того же имени — ошибка сборки.

Цена ошибки: продолжение группы без подписи — строки чужой группы; хвост второй группы открывает первую
страницу; список виден роли, которой он не положен; экран из уведомления правит меню где-то выше.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.bot import lists, paging, ui
from awgbot.bot.callbacks import FriendCB, ListCB, Menu, PageCB
from awgbot.bot.lists import router as lists_router
from awgbot.bot.place import Place
from awgbot.bot.roles import MAIN
from awgbot.bot.store import nav, open_store
from awgbot.render import chat as words
from awgbot.render.links import Link
from awgbot.render.lists import NOW, page_label
from tests5.bot._chat import telegram

CH = 7


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(lists, "_REGISTRY", dict(lists._REGISTRY))
    monkeypatch.setattr(paging, "_pages", {})


def kind(name: str, view: lists.View | None, *, branch: str = "*", roles: tuple[str, ...] = ("admin",),
         anchored: bool = False, seen: list[dict[str, Any]] | None = None) -> lists.Kind:
    async def build(ref: int, key: str, chat: int, **ctx: Any) -> lists.View | None:
        if seen is not None:
            seen.append({"ref": ref, "key": key, "chat": chat, **ctx})
        return view
    return lists.register(lists.Kind(name, branch, roles, build, anchored))


def groups(sizes: list[int], width: int = 10) -> lists.View:
    """Группы строк с подписью в начале каждой; anchors — начала групп."""
    rows: list[str] = []
    labels: list[int] = []
    for g, size in enumerate(sizes):
        labels.append(len(rows))
        rows.append(f"group{g}")
        rows += [f"g{g}r{i}".ljust(width, "x") for i in range(size)]
    return lists.View(title="📋 Groups", rows=rows, labels=tuple(labels), anchors=tuple(labels), count=str(sum(sizes)))


def text_of(parts) -> str:
    return parts[0]


def buttons(parts) -> list[str]:
    return [b.callback_data for row in parts[1].inline_keyboard for b in row]


async def pages_of(name: str, **kw: Any) -> list[str]:
    first = await lists.render(name, role="admin", br=MAIN, place=Place(CH), **kw)
    assert first is not None
    total = 1
    for data in buttons(first):
        if data.startswith("pg|"):
            total = max(total, PageCB.unpack(data).page + 1)
    out = []
    for p in range(total + 1):
        got = await lists.render(name, role="admin", br=MAIN, place=Place(CH), page=p, **kw)
        assert got is not None
        if text_of(got) not in out:
            out.append(text_of(got))
    return out


def body(text: str) -> list[str]:
    return text.split("\n\n", 1)[1].split("\n")


# ── реестр и роли ───────────────────────────────────────────────────────────

def test_a_second_kind_of_the_same_name_is_a_build_error():
    kind("dup", None)
    with pytest.raises(ValueError):
        kind("dup", None)


def test_a_kind_is_found_only_for_its_branch_and_its_words():
    kind("srv", None, branch="main", roles=("admin",))
    kind("both", None, branch="*", roles=("admin", "client"))
    assert lists.kind_for("srv", "admin", MAIN) is not None
    assert lists.kind_for("srv", "client", MAIN) is None
    assert lists.kind_for("both", "client", MAIN) is not None
    assert lists.kind_for("nosuch", "admin", MAIN) is None


# ── страницы ────────────────────────────────────────────────────────────────

async def test_a_continuation_page_repeats_the_label_of_its_group():
    kind("grp", groups([45, 5]))
    texts = await pages_of("grp")
    assert len(texts) >= 2
    second = body(texts[1])
    assert second[0] == "group0" and second[1].startswith("g0r"), second


async def test_every_row_is_shown_once_across_pages_apart_from_repeated_labels():
    view = groups([12, 40, 7])
    kind("all", view)
    texts = await pages_of("all")
    shown = [r for t in texts for r in body(t) if not r.startswith("group")]
    assert shown == [r for r in view.rows if not r.startswith("group")]


async def test_a_label_last_on_a_page_moves_to_the_next_page():
    # с подписями групп на странице 29 строк: подпись и 27 строк первой группы, 29-я — подпись второй
    kind("tail", groups([27, 10]))
    texts = await pages_of("tail")
    first, second = body(texts[0]), body(texts[1])
    assert first[-1] != "group1" and second[0] == "group1", (first[-1], second[0])


async def test_an_anchor_opens_the_page_of_its_group_and_is_remembered():
    view = groups([40, 40, 5])
    kind("anc", view, anchored=True)
    got = await lists.render("anc", role="admin", br=MAIN, place=Place(CH), ref=3, anchor=3)
    assert got is not None and "group2" in body(text_of(got))
    remembered = paging.page_of(Place(CH), lists.screen_name("anc"), 3)
    assert remembered > 0
    again = await lists.render("anc", role="admin", br=MAIN, place=Place(CH), ref=3, page=remembered)
    assert again is not None and text_of(again) == text_of(got)


async def test_an_anchor_outside_the_groups_keeps_the_page_from_memory():
    kind("out", groups([40, 40]), anchored=True)
    at_page = await lists.render("out", role="admin", br=MAIN, place=Place(CH), ref=9, page=1)
    got = await lists.render("out", role="admin", br=MAIN, place=Place(CH), ref=9, page=1, anchor=9)
    assert at_page is not None and got is not None and text_of(got) == text_of(at_page)
    assert paging.page_of(Place(CH), lists.screen_name("out"), 9) == 0


async def test_an_empty_kind_shows_its_empty_text_and_the_way_back():
    kind("none", lists.View(title="📋 Nothing", empty="EMPTY", back=ui.back("set:x")))
    got = await lists.render("none", role="admin", br=MAIN, place=Place(CH))
    assert got is not None and text_of(got) == "EMPTY" and buttons(got) == ["set:x"]
    assert got[1].inline_keyboard[0][0].text == words.BACK


async def test_the_head_carries_count_page_label_and_now_only_for_a_live_kind_opened_with_the_mark():
    kind("live", groups([50]))
    kind("dead", lists.View(title="📋 Snap", rows=["a"] * 3, live=False, at="AT", count="3"))
    marked = await lists.render("live", role="admin", br=MAIN, place=Place(CH), new=True)
    plain = await lists.render("live", role="admin", br=MAIN, place=Place(CH))
    snap = await lists.render("dead", role="admin", br=MAIN, place=Place(CH), new=True)
    assert marked is not None and plain is not None and snap is not None
    head = text_of(marked).split("\n", 1)[0]
    assert "50" in head and page_label(0, 2) in head and NOW in head
    assert NOW not in text_of(plain).split("\n", 1)[0]
    snap_head = text_of(snap).split("\n", 1)[0]
    assert NOW not in snap_head and snap_head.endswith("AT") and "3" in snap_head


async def test_paging_buttons_redraw_the_list_with_the_same_list_press():
    kind("nav", groups([60]))
    got = await lists.render("nav", role="admin", br=MAIN, place=Place(CH), ref=0, new=True)
    assert got is not None
    pg = [PageCB.unpack(d) for d in buttons(got) if d.startswith("pg|")]
    assert [p.page for p in pg] == [1] and pg[0].screen == lists.screen_name("nav")
    assert ListCB.unpack(pg[0].back) == ListCB(kind="nav", new=1)


@pytest.mark.parametrize("role, br, menu", [("admin", MAIN, Menu(action="main").pack()),
                                            ("invited", MAIN, FriendCB(action="refresh").pack())])
async def test_without_its_own_way_back_a_kind_leads_to_the_main_of_the_viewer(role, br, menu):
    kind("menu", lists.View(title="📋 M", rows=["a"]), roles=(role,))
    got = await lists.render("menu", role=role, br=br, place=Place(CH))
    assert got is not None and buttons(got) == [menu]
    assert got[1].inline_keyboard[0][0].text == words.TO_MENU


async def test_a_failing_builder_gives_no_screen():
    async def boom(ref: int, key: str, chat: int, **ctx: Any) -> lists.View:
        raise RuntimeError("x")
    lists.register(lists.Kind("boom", "*", ("admin",), boom))
    assert await lists.render("boom", role="admin", br=MAIN, place=Place(CH)) is None


async def test_the_builder_gets_the_update_data():
    seen: list[dict[str, Any]] = []
    kind("ctx", lists.View(title="📋 C", rows=["a"]), seen=seen)
    await lists.render("ctx", role="admin", br=MAIN, place=Place(CH), ref=4, key="k", db="DB", clock="CLOCK")
    assert seen == [{"ref": 4, "key": "k", "chat": CH, "role": "admin", "br": MAIN, "db": "DB", "clock": "CLOCK"}]


# ── нажатие и ссылка ────────────────────────────────────────────────────────

async def test_a_list_press_draws_the_page_from_memory_in_place_and_makes_it_the_live_menu(db):
    bot, tg = telegram()
    kind("press", groups([60]))
    old = tg.post(CH, "old", ui.rows(("a", "a")))
    await db.run(nav.touch, Place(CH), old)
    mid = tg.post(CH, "src", ui.rows(("b", "b")))
    paging.remember(Place(CH), lists.screen_name("press"), 0, 1)
    data = ListCB(kind="press").pack()
    await lists_router.list_screen(tg.press(CH, mid, data), ListCB.unpack(data), db=db, br=MAIN, role="admin")
    assert page_label(1, 3) in tg.chats[CH][mid]["text"]
    assert await db.run(nav.live, Place(CH)) == mid and tg.alive(CH) == [mid]
    assert tg.names()[-1] == "answerCallbackQuery"


@pytest.mark.parametrize("branch, roles, role, br", [("gateway", ("admin",), "admin", MAIN),
                                                     ("*", ("admin",), "client", MAIN)])
async def test_a_list_press_of_another_branch_or_role_is_answered_empty(db, branch, roles, role, br):
    bot, tg = telegram()
    kind("foreign", groups([3]), branch=branch, roles=roles)
    mid = tg.post(CH, "src", ui.rows(("b", "b")))
    data = ListCB(kind="foreign").pack()
    await lists_router.list_screen(tg.press(CH, mid, data), ListCB.unpack(data), db=db, br=br, role=role)
    assert tg.names() == ["answerCallbackQuery"] and tg.chats[CH][mid]["text"] == "src"


async def test_open_link_without_the_mark_draws_in_place_of_the_live_menu_from_the_first_page(db):
    bot, tg = telegram()
    kind("lnk", groups([60]))
    live = tg.post(CH, "menu", ui.rows(("a", "a")))
    await db.run(nav.touch, Place(CH), live)
    paging.remember(Place(CH), lists.screen_name("lnk"), 0, 1)
    cmd = tg.says(CH, "/start list-lnk")
    assert await lists.open_link(cmd, db, Link(kind="lnk"), role="admin", br=MAIN) is True
    assert not tg.has(CH, cmd.message_id)
    assert page_label(0, 3) in tg.chats[CH][live]["text"] and await db.run(nav.live, Place(CH)) == live
    assert paging.page_of(Place(CH), lists.screen_name("lnk")) == 0


async def test_open_link_with_the_mark_sends_a_new_message_below(db):
    bot, tg = telegram()
    kind("lnkn", groups([3]))
    live = tg.post(CH, "menu", ui.rows(("a", "a")))
    await db.run(nav.touch, Place(CH), live)
    cmd = tg.says(CH, "/start list-lnkn-n")
    assert await lists.open_link(cmd, db, Link(kind="lnkn", new=True), role="admin", br=MAIN) is True
    fresh = await db.run(nav.live, Place(CH))
    assert fresh not in (None, live) and tg.chats[CH][live]["text"] == "menu"
    assert tg.alive(CH) == [fresh], "прежнее меню не погасло"


@pytest.mark.parametrize("branch, roles, role, br", [("other", ("admin",), "admin", MAIN),
                                                     ("*", ("admin",), "invited", MAIN)])
async def test_open_link_of_a_kind_the_viewer_lacks_is_false_and_the_command_is_gone(db, branch, roles, role, br):
    bot, tg = telegram()
    kind("hidden", groups([3]), branch=branch, roles=roles)
    cmd = tg.says(CH, "/start list-hidden")
    assert await lists.open_link(cmd, db, Link(kind="hidden"), role=role, br=br) is False
    assert not tg.has(CH, cmd.message_id) and tg.names() == ["deleteMessage"]
