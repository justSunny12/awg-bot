"""Слой поверх экрана (`show.over`, `show.ask_over`), возврат из него и раскрытый блок при правке — на настоящем `Bot`
с посредником учёта.

Свойства: хозяин и слой — одно сообщение, панели у него нет; после ввода то же сообщение снова хозяин с панелью, а
ввода человека и переспросов в чате нет; уведомление хозяином не бывает; блок, в котором нажали, раскрыт и под слоем,
и после него, прочие правки приходят закрытыми.

Цена ошибки: панель под вопросом — уводит мимо ответа; возврат новым сообщением — экран прыгает вниз; слой на месте
уведомления — уведомление пропало; закрывшийся блок — человек теряет строку, в которой нажал.
"""
from __future__ import annotations

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.bot import screens, show
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.render import chat as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail
from tests5.bot._chat import BOT_ID, service
from tests5.bot._msgs import CHAT, MENU, Rig

HERE = Place(CHAT)
EXTEND, LIMIT, REFRESH, YES = "x:ext", "x:lim", "x:ref", "x:yes"
ASK = (rich.quote("Удалить?"), rich.row(rich.button("🗑 Удалить", YES, "danger"), rich.button("Отмена", "x:no")))


def host(n: int = 2, *, opened: str = "") -> str:
    """Экран с двумя блоками; счётчик в заголовке первого меняется — блок узнаётся не по нему."""
    return (rich.para("Главная")
            + rich.fold(f"👥 Профили · онлайн {n}", rich.facts([("a", rich.word("продлить", EXTEND))]), opened=opened == "p")
            + rich.fold("📱 Устройства", rich.para(rich.word("лимит", LIMIT)), opened=opened == "d")
            + rich.para(rich.word("🔄", REFRESH)))


@pytest.mark.parametrize("beside, left", [(True, 1), (False, 0)])
def test_the_button_a_layer_replaces_leaves_its_row_and_an_empty_row_goes(beside, left):
    """Точная подпись и только ряды: слово-кнопка в строке и соседние кнопки остаются."""
    more = (rich.button("➕ Профиль", "x:p"),) if beside else ()
    page = rich.para(rich.word("➕ Устройство", "x:word")) + rich.row(rich.button("➕ Устройство", "x:d", "primary"), *more)
    got = rich.without(page, "➕ Устройство")
    assert "x:d" not in got and "x:word" in got and got.count("<tg-button-row>") == left and ("x:p" in got) is beside
    assert rich.without(page, "") == page and rich.without(page, "➕ Устр") == page


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(screens, "_BUILDERS", {})
    r = Rig(tmp_path, monkeypatch)
    r.online = 2
    r.seen = []

    async def build(ref, **ctx):
        r.seen.append((ref, ctx))
        return host(r.online), MENU
    screens.register("main", build)
    yield r
    r.close()


def state() -> FSMContext:
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=BOT_ID, chat_id=CHAT, user_id=CHAT))


async def shown(rig: Rig, text: str | None = None) -> int:
    return int(await rig.run(show.send_menu_to(rig.bot, rig.db, HERE, host() if text is None else text, MENU)))


# ── слой ─────────────────────────────────────────────────────────────────────
async def test_a_question_is_a_layer_on_the_host_without_the_panel(rig):
    mid = await shown(rig)
    await rig.run(show.over(rig.tg.press(CHAT, mid, REFRESH), rig.db, "main", 7, ASK, {"role": "admin", "bot": None}))
    assert rig.text(mid) == rich.layered(host(), *ASK) and rig.kb(mid) is None
    assert [m for m in rig.tg.chats[CHAT]] == [mid] and nav.live(rig.db, HERE) == mid
    (ref, ctx), = rig.seen
    assert ref == 7 and ctx["role"] == "admin" and ctx["place"] == HERE and ctx["db"] is rig.db and "bot" not in ctx


async def test_a_layer_asked_from_a_note_comes_as_a_new_menu_and_the_note_stays(rig):
    live = await shown(rig)
    note = await rig.send_rich(rich.para("истекает"), MENU)
    await rig.run(show.over(rig.tg.press(CHAT, note), rig.db, "main", 0, ASK, {}))
    new = nav.live(rig.db, HERE)
    assert new not in (live, note) and rig.text(new) == rich.layered(host(), *ASK)
    assert rig.text(note) == rich.para("истекает") and rig.kb(note) == MENU and not rig.tg.has(CHAT, live)


@pytest.mark.parametrize("kind", ["nope", "old"], ids=["no-host", "host-without-blocks"])
async def test_without_a_host_the_layer_stands_alone(rig, kind):
    async def old(ref, **ctx):
        return "прежний\nвид", MENU
    screens.register("old", old)
    mid = await shown(rig)
    await rig.run(show.over(rig.tg.press(CHAT, mid), rig.db, kind, 0, ASK, {}))
    assert rig.text(mid) == "".join(ASK) and rig.kb(mid) is None


# ── ввод ─────────────────────────────────────────────────────────────────────
async def asked(rig: Rig, st: FSMContext, data: str = EXTEND) -> int:
    mid = await shown(rig)
    await rig.run(show.ask_over(rig.tg.press(CHAT, mid, data), rig.db, st, (rich.para("Имя"),), "main", 5, {}, step=2))
    return mid


async def test_an_input_is_a_layer_with_cancel_and_the_dialog_knows_the_host(rig):
    st = state()
    mid = await asked(rig, st, REFRESH)
    cancel = rich.row(rich.button(words.CANCEL, CancelCB(kind="main", ref=5).pack()))
    assert rig.text(mid) == rich.layered(host(), rich.para("Имя"), cancel) and rig.kb(mid) is None
    assert await st.get_data() == {"ctx_kind": "main", "ctx_ref": 5, "step": 2}


async def test_after_the_input_the_same_message_is_the_host_again(rig):
    st = state()
    mid = await asked(rig, st)
    typed, again = rig.tg.says(CHAT, "Ксюша"), rig.tg.says(CHAT, "x")
    await rig.run(show.keep_input(rig.db, typed))
    await rig.run(service(rig.tg, rig.db, CHAT))
    rig.online = 3
    await rig.run(show.back_to_context(typed, rig.db, await st.get_data()))
    assert set(rig.tg.chats[CHAT]) == {mid, again.message_id}
    assert rig.text(mid) == host(3, opened="p") and rig.kb(mid) == MENU
    assert nav.live(rig.db, HERE) == mid and content.pop(rig.db, HERE) == []


async def test_the_next_step_after_the_input_is_a_layer_in_the_place_of_the_prompt(rig):
    """Ввод человека убран, меню — то же сообщение; шаг не служебный: уборка его не снесёт."""
    st = state()
    mid = await asked(rig, st, REFRESH)
    typed = rig.tg.says(CHAT, "мама")
    await rig.run(show.keep_input(rig.db, typed))
    await rig.run(show.over_typed(typed, rig.db, "main", 3, ASK, {"role": "admin"}, state=st))
    assert rig.text(mid) == rich.layered(host(), *ASK) and rig.kb(mid) is None
    assert list(rig.tg.chats[CHAT]) == [mid] == [nav.live(rig.db, HERE)]
    assert content.pop(rig.db, HERE) == [] and rig.seen[-1][0] == 3


async def test_an_input_asked_from_a_note_keeps_the_new_menu_on_the_books_not_the_note(rig):
    note = await rig.send_rich(rich.para("истекает"), MENU)
    await rig.run(show.ask_over(rig.tg.press(CHAT, note), rig.db, state(), (rich.para("Имя"),), "main", 0, {}))
    assert content.pop(rig.db, HERE) == [nav.live(rig.db, HERE)] != [note]


async def test_with_no_screen_to_return_to_the_prompt_goes_and_the_refusal_is_said(rig, monkeypatch):
    st = state()
    mid = await asked(rig, st)
    monkeypatch.setattr(screens, "_BUILDERS", {})
    await rig.run(show.back_to_context(rig.tg.says(CHAT, "5"), rig.db, {}, fail="нельзя"))
    assert not rig.tg.has(CHAT, mid) and nav.live(rig.db, HERE) is None
    assert [m.text for n, m in rig.tg.calls if n == "sendMessage"] == [fail("Нельзя")]


# ── раскрытый блок ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("data, opened", [(EXTEND, "p"), (LIMIT, "d"), (REFRESH, ""), ("x:unknown", "")])
async def test_the_fold_pressed_in_comes_open_and_the_rest_closed(rig, data, opened):
    mid = await shown(rig)
    await rig.run(show.edit(rig.tg.press(CHAT, mid, data), rig.db, host(3), MENU))
    assert rig.text(mid) == host(3, opened=opened)


async def test_the_fold_stays_open_under_the_layer_and_after_the_answer(rig):
    mid = await shown(rig)
    await rig.run(show.over(rig.tg.press(CHAT, mid, LIMIT), rig.db, "main", 0, ASK, {}))
    under, layer, inside = rich.split(rig.text(mid))
    assert (under, layer) == (host(opened="d"), "".join(ASK)) and inside, "слой — не в блоке, где нажали"
    await rig.run(show.edit(rig.tg.press(CHAT, mid, YES), rig.db, host(4), MENU))
    assert rig.text(mid) == host(4, opened="d")
    await rig.run(show.edit(rig.tg.press(CHAT, mid, REFRESH), rig.db, host(5), MENU))
    assert rig.text(mid) == host(5)


async def test_an_unreadable_record_shows_the_screen_with_the_folds_closed(rig, monkeypatch):
    mid = await shown(rig)

    def broken(*_: object) -> None:
        raise RuntimeError("DUMMY")
    monkeypatch.setattr(show.msgs, "get", broken)
    await rig.run(show.edit(rig.tg.press(CHAT, mid, EXTEND), rig.db, host(3), MENU))
    assert rig.text(mid) == host(3)
