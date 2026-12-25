"""Исход действия на хозяине (`show.tell`, `outcome.done_here`, `outcome.done_anew`, `show.back_to_context`) — на
настоящем `Bot` с посредником учёта.

Свойства: ответ на нажатие свободен — хозяин как есть и всплывашка, отказ — окном; ответ уже взят сторожем или
нажатия нет (ввод) — удача подсветкой значения своей строки, отказ — слоем на хозяине: повторяемый — над подсказкой,
ввод жив, прочий — причина и «Закрыть», ввод закрыт; человек уже нажал или написал другое — ни подсветки, ни слоя;
экран прежнего вида — итог первой строкой, как прежде, у богатого первой строки нет; уведомление после действия
сохраняет «Скрыть»; второй ответ на нажатие на учёте не уходит.

Цена ошибки: исход, сказанный всплывашкой после сторожа, человек не увидит; подсветка или слой на экране, который
человек уже открыл, — неправда о нём; живой ввод после неизвестного исхода зовёт повторить вслепую; строка итога на
богатом экране ломает его вид; уведомление без «Скрыть» не убрать.
"""
from __future__ import annotations

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from awgbot.bot import outcome, screens, show
from awgbot.bot.callbacks import CancelCB
from awgbot.bot.keyboards.common import append_hide_row, hide_only
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav
from awgbot.bot.tg import answers
from awgbot.render import chat as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail, toast_cap
from tests5.bot._chat import BOT_ID
from tests5.bot._msgs import CHAT, MENU, Rig

HERE = Place(CHAT)
LIMIT = "📱 Лимит"


def host(limit: str = "5") -> str:
    return rich.head("Ксюша") + rich.facts([(LIMIT, limit), ("Трафик", "5")])


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(answers, "_presses", {})
    monkeypatch.setattr(answers, "_last", {})


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(screens, "_BUILDERS", {})
    r = Rig(tmp_path, monkeypatch)
    r.body = host()

    async def build(ref, **ctx):
        return r.body, MENU
    screens.register("main", build)
    yield r
    r.close()


def state() -> FSMContext:
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=BOT_ID, chat_id=CHAT, user_id=CHAT))


async def menu(rig: Rig) -> int:
    return int(await rig.run(show.send_menu_to(rig.bot, rig.db, HERE, host(), MENU)))


def close(kind: str = "main", ref: int = 0) -> str:
    return rich.row(rich.button(words.CLOSE, CancelCB(kind=kind, ref=ref).pack()))


def warned(rig: Rig) -> list[str]:
    """Отказы сообщением «⚠️ …» со «Скрыть»."""
    return [str(v["text"]) for v in rig.tg.chats[CHAT].values()
            if str(v["text"]).startswith("⚠️") and v["kb"] is not None and v["kb"].model_dump() == hide_only().model_dump()]


def fail_line(said: str) -> str:
    """Строка отказа: причина со строчной становится предложением — где бы отказ ни был сказан."""
    return fail(said[:1].upper() + said[1:])


def warn(said: str) -> str:
    return rich.para(fail_line(said))


# ── нажатие ──────────────────────────────────────────────────────────────────
async def test_a_free_answer_is_the_toast_over_the_plain_host(rig):
    mid = await menu(rig)
    rig.body = host("7")
    cb = rig.tg.press(CHAT, mid)
    with answers.track(cb):
        await rig.run(outcome.done_here(cb, rig.db, ("main", 0), {}, toast="ok", mark=LIMIT))
    assert rig.text(mid) == host("7") and rig.kb(mid) == MENU and rig.tg.toasts == ["ok"]


async def test_a_taken_answer_marks_the_new_value_and_says_nothing_more(rig):
    mid = await menu(rig)
    rig.body = host("7")
    cb = rig.tg.press(CHAT, mid)
    answers.arrived(cb)
    with answers.track(cb):
        assert answers.take(cb.id)                                 # сторож взял ответ
        await rig.run(outcome.done_here(cb, rig.db, ("main", 0), {}, toast="ok", mark=LIMIT))
    assert rig.text(mid) == rich.head("Ксюша") + rich.facts([(LIMIT, rich.mark("7")), ("Трафик", "5")])
    assert rig.tg.toasts == []


async def test_a_taken_answer_after_another_press_in_the_chat_marks_nothing(rig):
    mid = await menu(rig)
    cb, other = rig.tg.press(CHAT, mid, "a"), rig.tg.press(CHAT, rig.tg.post(CHAT), "b")
    answers.arrived(cb)
    answers.arrived(other)
    with answers.track(cb):
        answers.take(cb.id)
        await rig.run(outcome.done_here(cb, rig.db, ("main", 0), {}, mark=LIMIT))
        assert rig.text(mid) == host()
        await rig.run(show.tell(cb, rig.db, (host(), MENU), fail="нельзя"))
    # чужой экран не тронут, отказ — сообщением ниже, не меню
    assert rig.text(mid) == host() and rig.kb(mid) == MENU and rig.tg.toasts == []
    assert warned(rig) == [fail_line("нельзя")] and nav.live(rig.db, HERE) == mid


async def test_a_mark_of_a_target_that_did_not_build_is_not_put_on_the_main(rig):
    mid = await menu(rig)
    cb = rig.tg.press(CHAT, mid)
    with answers.track(cb):
        answers.take(cb.id)
        await rig.run(outcome.done_here(cb, rig.db, ("gone", 1), {}, mark=LIMIT))
    assert rig.text(mid) == host()


async def test_a_free_refusal_is_a_window_over_the_reread_host(rig):
    mid = await menu(rig)
    cb = rig.tg.press(CHAT, mid)
    with answers.track(cb):
        await rig.run(show.tell(cb, rig.db, (host("7"), MENU), fail="нельзя"))
    assert rig.text(mid) == host("7") and rig.tg.toasts == [toast_cap("нельзя")]


async def test_a_taken_refusal_on_an_old_screen_is_one_message_and_the_screen_as_is(rig):
    mid = await menu(rig)
    rig.body = "Профиль Ксюша"
    cb = rig.tg.press(CHAT, mid)
    answers.guard(rig.bot.session)
    with answers.track(cb):
        assert answers.take(cb.id)
        await cb.answer(words.WORKING)                                          # сторож ответил
        await rig.run(show.tell(cb, rig.db, ("Профиль Ксюша", MENU), fail="нельзя"))
        await cb.answer(toast_cap("ещё отказ"), show_alert=True)              # тот же отказ входом — второго нет
    assert rig.text(mid) == "Профиль Ксюша" and warned(rig) == [fail_line("нельзя")]
    assert rig.tg.toasts == [words.WORKING]
    assert nav.live(rig.db, HERE) == mid


async def test_a_taken_refusal_is_a_layer_with_close_on_the_host(rig):
    mid = await menu(rig)
    cb = rig.tg.press(CHAT, mid)
    with answers.track(cb):
        answers.take(cb.id)
        await rig.run(show.tell(cb, rig.db, (host(), MENU), fail="нельзя", back=("cl", 4)))
    assert rig.text(mid) == rich.layered(host(), warn("нельзя"), close("cl", 4)) and rig.kb(mid) is None
    assert rig.tg.toasts == [] and warned(rig) == []


@pytest.mark.parametrize("taken", [False, True])
async def test_an_old_screen_keeps_the_outcome_as_the_first_line(rig, taken):
    mid = await menu(rig)
    rig.body = "Профиль Ксюша"
    cb = rig.tg.press(CHAT, mid)
    with answers.track(cb):
        if taken:
            answers.take(cb.id)
        await rig.run(outcome.done_here(cb, rig.db, ("main", 0), {}, note="✅ готово", mark=LIMIT))
    assert rig.text(mid) == show.noted("✅ готово", "Профиль Ксюша") == "✅ готово\n\nПрофиль Ксюша"


@pytest.mark.parametrize("said, lost", [({}, True), ({"toast": "готово"}, False), ({"mark": LIMIT}, False), ({"fail": "нельзя"}, False)])
async def test_a_rich_screen_gets_no_first_line_and_an_outcome_nobody_said_is_logged(rig, caplog, said, lost):
    mid = await menu(rig)
    cb = rig.tg.press(CHAT, mid)
    await rig.run(outcome.done_here(cb, rig.db, ("main", 0), {}, note="✅ готово", **said))
    assert rig.text(mid) == host() and show.noted("✅ готово", host()) == host()
    assert (show.LOST in caplog.text) is lost


@pytest.mark.parametrize("pressed", [False, True])
async def test_a_refusal_named_both_ways_is_said_once_by_the_kind_of_the_screen(rig, pressed):
    async def refuse() -> None:
        if pressed:
            await rig.run(outcome.done_here(rig.tg.press(CHAT, mid), rig.db, ("main", 0), {}, fail="нельзя", note=fail("нельзя")))
        else:
            await rig.run(show.back_to_context(rig.tg.says(CHAT, "x"), rig.db, {}, fail="нельзя", note=fail("нельзя")))
    mid = await menu(rig)
    await refuse()
    assert rig.text(mid) == (host() if pressed else rich.layered(host(), warn("нельзя"), close()))
    assert [t for t in rig.tg.toasts if t] == ([toast_cap("нельзя")] if pressed else []) and warned(rig) == []
    rig.tg.toasts.clear()
    rig.body = "Профиль Ксюша"
    await refuse()
    assert rig.text(mid) == show.noted(fail("нельзя"), "Профиль Ксюша")
    assert [t for t in rig.tg.toasts if t] == [] and warned(rig) == [f for f in warned(rig) if f == rig.text(mid)]


async def test_a_note_keeps_hide_and_the_target_comes_below(rig):
    live = await menu(rig)
    note = await rig.send_rich(rich.para("истекает"), append_hide_row(MENU))
    cb = rig.tg.press(CHAT, note)
    with answers.track(cb):
        await rig.run(outcome.done_anew(cb, rig.db, ("main", 0), {}, toast="ok"))
    now = nav.live(rig.db, HERE)
    # по содержимому: кнопки, взятые из нажатого сообщения, несут привязку к боту, и модели с новыми не равны
    assert rig.kb(note).model_dump() == hide_only().model_dump()
    assert not rig.tg.has(CHAT, live) and now not in (live, note)
    assert rig.text(now) == host() and rig.tg.toasts == ["ok"]


async def test_a_pressed_live_menu_goes_with_the_target_below_and_is_not_dimmed(rig):
    live = await menu(rig)
    cb = rig.tg.press(CHAT, live)
    with answers.track(cb):
        await rig.run(outcome.done_anew(cb, rig.db, ("main", 0), {}, toast="ok"))
    assert not rig.tg.has(CHAT, live) and "editMessageReplyMarkup" not in rig.tg.names()
    assert rig.text(nav.live(rig.db, HERE)) == host() and rig.tg.toasts == ["ok"]


async def test_the_guard_lets_one_answer_of_a_tracked_press_and_all_of_an_untracked(rig):
    mid = await menu(rig)
    answers.guard(rig.bot.session)
    tracked, free = rig.tg.press(CHAT, mid, "a"), rig.tg.press(CHAT, mid, "b")
    with answers.track(tracked):
        assert await tracked.answer("один") and await tracked.answer("два")
        assert answers.spent(tracked.id) and not answers.take(tracked.id)
    await free.answer("три")
    await free.answer("четыре")
    assert rig.tg.toasts == ["один", "три", "четыре"]


# ── после ввода ──────────────────────────────────────────────────────────────
async def asked(rig: Rig, st: FSMContext) -> int:
    mid = await menu(rig)
    await rig.run(show.ask_over(rig.tg.press(CHAT, mid), rig.db, st, (rich.para("Лимит?"),), "main", 0, {}))
    return mid


async def test_after_the_input_the_new_value_is_marked_on_the_host(rig):
    st = state()
    mid = await asked(rig, st)
    typed = rig.tg.says(CHAT, "7")
    answers.arrived(typed)
    rig.body = host("7")
    await rig.run(show.back_to_context(typed, rig.db, await st.get_data(), mark=LIMIT, state=st))
    assert rig.text(mid) == rich.marked(host("7"), LIMIT) != host("7") and rig.kb(mid) == MENU


async def test_a_final_refusal_after_the_input_is_a_layer_with_close_and_the_input_ends(rig):
    st = state()
    mid = await asked(rig, st)
    await rig.run(show.back_to_context(rig.tg.says(CHAT, "7"), rig.db, await st.get_data(), fail="нет ответа",
                                       state=st))
    assert rig.text(mid) == rich.layered(host(), warn("нет ответа"), close()) and rig.kb(mid) is None
    assert await st.get_data() == {} and content.pop(rig.db, HERE) == []


async def test_a_refusal_to_retry_keeps_the_input_alive_under_the_warning(rig):
    st = state()
    mid = await asked(rig, st)
    prompt = (rich.para("Лимит?"),)
    await rig.run(show.back_to_context(rig.tg.says(CHAT, "x"), rig.db, await st.get_data(), fail="не число",
                                       again=prompt, state=st))
    cancel = rich.row(rich.button(words.CANCEL, CancelCB(kind="main", ref=0).pack()))
    assert rig.text(mid) == rich.layered(host(), warn("не число"), *prompt, cancel)
    assert (await st.get_data())["ctx_kind"] == "main" and content.pop(rig.db, HERE) == [mid]


async def test_an_outcome_after_another_press_puts_neither_mark_nor_layer(rig):
    st = state()
    mid = await asked(rig, st)
    typed = rig.tg.says(CHAT, "7")
    answers.arrived(typed)
    answers.arrived(rig.tg.press(CHAT, mid))
    await rig.run(show.back_to_context(typed, rig.db, await st.get_data(), fail="нет ответа"))
    assert rig.text(mid) == host() and rig.kb(mid) == MENU
    assert warned(rig) == [fail_line("нет ответа")] and nav.live(rig.db, HERE) == mid


# ── подсветка строки ─────────────────────────────────────────────────────────
def test_marked_lights_the_value_of_the_named_row_only():
    nest = rich.NEST + "Лимит"
    body = rich.facts([(LIMIT, "5"), (nest, "5"), (LIMIT, "6")])
    assert rich.marked(body, nest) == rich.facts([(LIMIT, "5"), (nest, rich.mark("5")), (LIMIT, "6")])
    assert rich.marked(body, LIMIT) == rich.facts([(LIMIT, rich.mark("5")), (nest, "5"), (LIMIT, "6")])
    assert rich.marked(body, "нет такой") == body == rich.marked(body, "")
    once = rich.marked(body, LIMIT)
    assert rich.marked(once, LIMIT) == once
