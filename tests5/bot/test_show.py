"""Помощники показа: одно живое меню в чате, служебные сообщения, приглашения к вводу.

Свойства: после любой последовательности показов, переходов и сообщений в чате ровно одно сообщение с
кнопками, и это живое меню хранилища; «без изменений» — ни одной отправки; отказ правки — новым
сообщением, и если правилось живое меню, следующее меню убирает именно новое; /start удаляет всю
историю меню пачками по 100 с откатом на поштучное и живое меню вне истории; служебные убираются при возврате, кроме
названного; приглашение, ставшее экраном, уборкой не сносится; удалённое живое меню забывается.

Цена ошибки: в чате два живых меню — старые кнопки ведут в прошлое состояние; секрет остаётся в
истории чата; следующий показ правит пустоту и человек не видит экрана.
"""
from __future__ import annotations

import random

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from awgbot.bot import screens, show, tidy
from awgbot.bot.keyboards import common as kb
from awgbot.bot.place import Place
from awgbot.bot.store import content, nav, open_store
from tests5.bot._chat import BOT_ID, NOT_MODIFIED, telegram

CH = 7


def menu(label: str = "a") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, callback_data=label)]])


@pytest.fixture
def db(tmp_path):
    d = open_store(tmp_path / "ui")
    yield d
    d.close()


@pytest.fixture
def chat():
    return telegram()


@pytest.fixture(autouse=True)
def _no_screens(monkeypatch):
    monkeypatch.setattr(screens, "_BUILDERS", {})


def state() -> FSMContext:
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=BOT_ID, chat_id=CH, user_id=CH))


async def live_menu(bot, tg, db, text="m", label="a") -> int:
    return await show.send_menu_to(bot, db, Place(CH), text, menu(label))


def one_live(tg, db) -> None:
    assert tg.alive(CH) == [nav.live(db, Place(CH))]


# ── правка ──────────────────────────────────────────────────────────────

async def test_edit_not_modified_sends_nothing(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db, "m")
    tg.calls.clear()
    await show.edit(tg.press(CH, mid), db, "m", menu())
    assert tg.names() == ["editMessageText"] and nav.live(db, Place(CH)) == mid
    one_live(tg, db)


async def test_edit_refused_sends_anew_and_new_becomes_live(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    press = tg.press(CH, mid)
    del tg.chats[CH][mid]                                  # человек удалил меню
    await show.edit(press, db, "n", menu("b"))
    new = nav.live(db, Place(CH))
    assert new != mid and tg.chats[CH][new]["text"] == "n"
    tg.calls.clear()
    await show.send_menu_to(bot, db, Place(CH), "next", menu("c"))
    assert [m.message_id for n, m in tg.calls if n == "deleteMessage"] == [new]
    one_live(tg, db)


async def test_edit_refused_on_other_message_leaves_live_menu(chat, db):
    bot, tg = chat
    other = tg.post(CH, "old", menu("o"))
    mid = await live_menu(bot, tg, db)
    press = tg.press(CH, other)
    del tg.chats[CH][other]
    await show.edit(press, db, "n", None)
    assert nav.live(db, Place(CH)) == mid and "sendMessage" in tg.names()


async def test_edit_other_bad_request_is_not_swallowed_as_not_modified(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    tg.fail["editMessageText"] = ["Bad Request: message can't be edited"]
    await show.edit(tg.press(CH, mid), db, "n", menu("b"))
    assert nav.live(db, Place(CH)) != mid and "sendMessage" in tg.names()
    one_live(tg, db)
    assert not tg.has(CH, mid)


async def test_edit_nav_makes_pressed_message_live_and_deletes_previous(chat, db):
    bot, tg = chat
    first = tg.post(CH, "note", menu("a"))                 # уведомление с кнопкой
    second = await live_menu(bot, tg, db, label="b")
    await show.edit_nav(tg.press(CH, first), db, "f", menu("f"))
    assert nav.live(db, Place(CH)) == first and tg.alive(CH) == [first]
    assert not tg.has(CH, second)


async def test_edit_nav_on_live_menu_does_not_dim_it(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    tg.calls.clear()
    await show.edit_nav(tg.press(CH, mid), db, "f", menu("f"))
    assert tg.names() == ["editMessageText"]
    one_live(tg, db)


# ── показ новым ─────────────────────────────────────────────────────────

async def test_send_menu_deletes_previous_after_the_new_one_and_keep_is_left_alone(chat, db):
    bot, tg = chat
    prev = await live_menu(bot, tg, db)
    msg = tg.says(CH)
    tg.calls.clear()
    await show.send_menu(msg, db, "x", menu("x"))
    assert not tg.has(CH, prev) and tg.names() == ["sendMessage", "deleteMessage"]
    one_live(tg, db)
    trace = nav.live(db, Place(CH))
    tg.calls.clear()
    await show.send_menu(msg, db, "y", menu("y"), keep=trace)
    assert tg.names() == ["sendMessage"] and tg.has(CH, trace)


async def test_a_new_menu_that_did_not_go_out_leaves_the_previous_one(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    tg.fail["sendMessage"] = [ConnectionError("down")]
    with pytest.raises(ConnectionError):
        await show.send_menu_to(bot, db, Place(CH), "x", menu("x"))
    one_live(tg, db)
    assert nav.live(db, Place(CH)) == mid


async def test_a_failure_to_delete_or_dim_does_not_stop_the_new_menu(chat, db):
    bot, tg = chat
    await live_menu(bot, tg, db)
    tg.fail["deleteMessage"] = [ConnectionError("down")]
    tg.fail["editMessageReplyMarkup"] = [ConnectionError("down")]
    mid = await show.send_menu_to(bot, db, Place(CH), "x", menu("x"))
    assert nav.live(db, Place(CH)) == mid


async def test_send_menu_to_returns_the_live_menu(chat, db):
    bot, tg = chat
    mid = await show.send_menu_to(bot, db, Place(CH), "x", menu())
    assert nav.live(db, Place(CH)) == mid and tg.chats[CH][mid]["text"] == "x"


# ── /start и удаление пачками ───────────────────────────────────────────

async def test_purge_menus_deletes_whole_history_and_forgets_live(chat, db):
    bot, tg = chat
    ids = [await live_menu(bot, tg, db, label=str(i)) for i in range(5)]
    await tidy.purge_menus(bot, db, Place(CH))
    assert not any(tg.has(CH, i) for i in ids)
    assert nav.live(db, Place(CH)) is None and nav.pop_history(db, Place(CH)) == []


async def test_purge_menus_deletes_live_menu_outside_history(chat, db):
    """Живое меню, ставшее живым мимо истории (завершитель и экран на его месте), уходит вместе с ней:
    после /start в чате ровно одно живое меню — новое."""
    bot, tg = chat
    first = await live_menu(bot, tg, db)
    await show.content_finisher(tg.says(CH), db, "done", "admin")
    fin = nav.live(db, Place(CH))
    await show.show_parts(tg.says(CH), db, "screen", menu("s"))     # экран на месте завершителя
    await tidy.purge_menus(bot, db, Place(CH))
    assert not tg.has(CH, first) and not tg.has(CH, fin) and nav.live(db, Place(CH)) is None
    await show.send_menu(tg.says(CH), db, "m", menu("m"))
    one_live(tg, db)


async def test_purge_menus_deletes_the_live_menu_once(chat, db):
    """Живое меню из истории не удаляется вторым запросом: пачкой — прошлые, оно — отдельно, после них."""
    bot, tg = chat
    ids = [await live_menu(bot, tg, db, label=str(i)) for i in range(2)]
    tg.calls.clear()
    await tidy.purge_menus(bot, db, Place(CH))
    assert [list(m.message_ids) for n, m in tg.calls if n == "deleteMessages"] == [ids[:1]]
    assert [m.message_id for n, m in tg.calls if n == "deleteMessage"] == [ids[1]]
    assert tg.names().index("deleteMessages") < tg.names().index("deleteMessage")


async def test_purge_menus_falls_back_to_one_by_one(chat, db):
    bot, tg = chat
    ids = [await live_menu(bot, tg, db, label=str(i)) for i in range(3)]
    tg.calls.clear()
    tg.fail["deleteMessages"] = ["Bad Request: message to delete not found"]
    await tidy.purge_menus(bot, db, Place(CH))
    assert not any(tg.has(CH, i) for i in ids) and nav.live(db, Place(CH)) is None
    assert tg.names().count("deleteMessage") == 3


async def test_delete_many_batches_by_hundred(chat):
    bot, tg = chat
    ids = [tg.post(CH) for _ in range(150)]
    await tidy.delete_many(bot, CH, ids)
    batches = [len(m.message_ids) for n, m in tg.calls if n == "deleteMessages"]
    assert batches == [100, 50] and tg.chats[CH] == {}


async def test_delete_many_fallback_only_for_the_failed_batch(chat):
    bot, tg = chat
    ids = [tg.post(CH) for _ in range(150)]
    tg.fail["deleteMessages"] = [ConnectionError("down")]
    await tidy.delete_many(bot, CH, ids + [0])
    assert tg.names().count("deleteMessage") == 100 and tg.chats[CH] == {}


# ── служебные сообщения ─────────────────────────────────────────────────

async def test_cleanup_removes_tracked_except_keep_and_forgets_deleted_live(chat, db):
    bot, tg = chat
    a, b = tg.says(CH), tg.says(CH)
    await show.ask_tracked(a, db, "q")
    for m in (a, b):
        await db.run(content.add, Place(CH), m.message_id)
    fin = tg.post(CH, "f", menu("f"))
    await db.run(nav.set_live, Place(CH), fin)
    await db.run(content.add, Place(CH), fin)
    await tidy.cleanup_content(bot, db, Place(CH), keep=b.message_id)
    assert set(tg.chats[CH]) == {b.message_id}
    assert nav.live(db, Place(CH)) is None and content.pop(db, Place(CH)) == []


async def test_a_new_menu_deletes_an_open_prompt_and_takes_it_off_the_books(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    await show.ask_here(tg.press(CH, mid), db, state(), "prompt", "dev", 5)
    new = await show.send_menu_to(bot, db, Place(CH), "main", menu("m"))
    assert not tg.has(CH, mid)
    assert nav.live(db, Place(CH)) == new and content.pop(db, Place(CH)) == []
    one_live(tg, db)


async def test_a_new_menu_deletes_a_live_issued_key(chat, db):
    bot, tg = chat
    await live_menu(bot, tg, db)
    msg = tg.says(CH)
    key = await show.content_out(msg, db, lambda: msg.answer("DUMMY-key", reply_markup=menu("k")), issued=True)
    await show.send_menu_to(bot, db, Place(CH), "main", menu("m"))
    assert not tg.has(CH, key.message_id) and content.pop(db, Place(CH)) == []
    one_live(tg, db)


async def test_a_new_menu_deletes_a_live_finisher_without_a_key(chat, db):
    bot, tg = chat
    await live_menu(bot, tg, db)
    msg = tg.says(CH)
    fin = await show.content_out(msg, db, lambda: msg.answer("fin", reply_markup=menu("f")))
    await show.send_menu_to(bot, db, Place(CH), "main", menu("m"))
    assert not tg.has(CH, fin.message_id) and content.pop(db, Place(CH)) == []


async def test_prompt_that_became_a_screen_survives_cleanup(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    st = state()
    await show.ask_here(tg.press(CH, mid), db, st, "prompt", "dev", 5, step=2)
    assert await st.get_data() == {"ctx_kind": "dev", "ctx_ref": 5, "step": 2}
    assert tg.chats[CH][mid]["kb"] == kb.cancel_input("dev", 5)
    await show.show_parts(tg.says(CH), db, "screen", menu("s"))
    await tidy.cleanup_content(bot, db, Place(CH))
    assert tg.has(CH, mid) and nav.live(db, Place(CH)) == mid
    one_live(tg, db)


async def test_ask_here_prompt_is_cleaned_with_the_input(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    await show.ask_here(tg.press(CH, mid), db, state(), "prompt", "dev")
    typed = tg.says(CH, "5")
    await db.run(content.add, Place(CH), typed.message_id)
    await tidy.cleanup_content(bot, db, Place(CH))
    assert not tg.has(CH, mid) and not tg.has(CH, typed.message_id) and nav.live(db, Place(CH)) is None


async def test_show_parts_new_sends_and_deletes(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    await show.show_parts(tg.says(CH), db, "s", menu("s"), new=True)
    assert nav.live(db, Place(CH)) != mid and not tg.has(CH, mid)
    one_live(tg, db)


@pytest.mark.parametrize("why", ["Bad Request: message to edit not found", ConnectionError("down")])
async def test_show_parts_edit_refused_sends_anew(chat, db, why):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    tg.fail["editMessageText"] = [why]
    await show.show_parts(tg.says(CH), db, "s", menu("s"))
    assert nav.live(db, Place(CH)) != mid
    one_live(tg, db)


async def test_show_parts_not_modified_sends_nothing(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db, "m")
    await show.show_parts(tg.says(CH), db, "m", menu())
    assert "sendMessage" not in tg.names()[1:] and nav.live(db, Place(CH)) == mid


async def test_show_parts_without_live_menu_sends_menu(chat, db):
    bot, tg = chat
    await show.show_parts(tg.says(CH), db, "s", menu("s"))
    one_live(tg, db)


async def test_show_screen_removes_command_even_without_screen(chat, db):
    bot, tg = chat
    cmd = tg.says(CH, "/start x")
    assert await show.show_screen(cmd, db, "nope", 3) is False
    assert not tg.has(CH, cmd.message_id) and "sendMessage" not in tg.names()


async def test_show_screen_draws_on_live_menu(chat, db):
    bot, tg = chat
    seen = []

    async def card(ref, **ctx):
        seen.append((ref, ctx))
        return "card", menu("c")
    screens.register("card", card)
    mid = await live_menu(bot, tg, db)
    cmd = tg.says(CH, "/start c")
    assert await show.show_screen(cmd, db, "card", 3, role="admin") is True
    assert seen == [(3, {"place": Place(CH), "role": "admin"})]
    assert tg.chats[CH][mid]["text"] == "card" and not tg.has(CH, cmd.message_id)


async def test_back_to_context_cleans_and_draws_context_or_main(chat, db):
    bot, tg = chat
    calls = []

    async def builder(name):
        async def b(ref, **ctx):
            calls.append((name, ref, ctx.get("note")))
            return (name, menu(name)) if name != "gone" else None
        return b
    screens.register("dev", await builder("dev"))
    screens.register("gone", await builder("gone"))
    screens.register("main", await builder("main"))
    typed = tg.says(CH, "5")
    await db.run(content.add, Place(CH), typed.message_id)
    await show.back_to_context(typed, db, {"ctx_kind": "dev", "ctx_ref": 4}, note="ok")
    # итог клеит показ, сборщику экрана он не передаётся
    assert not tg.has(CH, typed.message_id) and calls == [("dev", 4, None)]
    assert tg.chats[CH][nav.live(db, Place(CH))]["text"] == "ok\n\ndev"
    await show.back_to_context(tg.says(CH), db, {"ctx_kind": "gone"})
    assert calls[-2:] == [("gone", 0, None), ("main", 0, None)]
    assert tg.chats[CH][nav.live(db, Place(CH))]["text"] == "main"
    one_live(tg, db)


async def test_back_to_context_without_any_screen_sends_nothing(chat, db):
    bot, tg = chat
    await show.back_to_context(tg.says(CH), db, {})
    assert "sendMessage" not in tg.names()


# ── завершитель, секрет, удаление под кнопкой ───────────────────────────

async def test_content_finisher_is_live_and_tracked(chat, db):
    bot, tg = chat
    prev = await live_menu(bot, tg, db)
    await show.content_finisher(tg.says(CH), db, "done", "admin")
    fin = nav.live(db, Place(CH))
    assert fin != prev and tg.chats[CH][fin]["kb"] == kb.to_menu() and not tg.has(CH, prev)
    assert content.pop(db, Place(CH)) == [fin]
    assert fin not in nav.pop_history(db, Place(CH))


async def test_content_finisher_of_invited_needs_markup(chat, db):
    bot, tg = chat
    with pytest.raises(ValueError):
        await show.content_finisher(tg.says(CH), db, "done", "invited")
    assert "sendMessage" not in tg.names()
    await show.content_finisher(tg.says(CH), db, "done", "invited", menu("fr"))
    assert tg.chats[CH][nav.live(db, Place(CH))]["kb"] == menu("fr")


async def test_forget_secret_deletes_and_failure_is_silent(chat):
    bot, tg = chat
    msg = tg.says(CH, "DUMMY")
    await tidy.forget_secret(msg)
    assert not tg.has(CH, msg.message_id)
    await tidy.forget_secret(msg)                          # уже удалено — молча


async def test_drop_message_deletes_and_forgets_live(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    await show.drop_message(tg.press(CH, mid), db)
    assert not tg.has(CH, mid) and nav.live(db, Place(CH)) is None


async def test_drop_message_refused_dims_and_keeps_pointer(chat, db):
    bot, tg = chat
    mid = await live_menu(bot, tg, db)
    tg.fail["deleteMessage"] = ["Bad Request: message can't be deleted"]
    await show.drop_message(tg.press(CH, mid), db)
    assert tg.has(CH, mid) and tg.chats[CH][mid]["kb"] is None and nav.live(db, Place(CH)) == mid


async def test_forget_nav_if_takes_one_or_many(db):
    await db.run(nav.set_live, Place(CH), 9)
    await tidy.forget_nav_if(db, Place(CH), [1, 2])
    assert nav.live(db, Place(CH)) == 9
    await tidy.forget_nav_if(db, Place(CH), 9)
    assert nav.live(db, Place(CH)) is None


# ── одно живое меню после любой последовательности ─────────────────────

@pytest.mark.parametrize("seed", range(8))
async def test_exactly_one_live_menu_after_any_sequence(chat, db, seed):
    bot, tg = chat
    rnd = random.Random(seed)
    await live_menu(bot, tg, db)
    for step in range(25):
        live = nav.live(db, Place(CH))
        op = rnd.choice(["send", "nav", "same", "gone", "parts", "new", "ask", "back", "fin", "purge"])
        if op == "send":
            await show.send_menu(tg.says(CH), db, f"s{step}", menu(f"s{step}"))
        elif op == "nav" and live is not None:
            await show.edit_nav(tg.press(CH, live), db, f"n{step}", menu(f"n{step}"))
        elif op == "same" and live is not None:
            v = tg.chats[CH][live]
            await show.edit_nav(tg.press(CH, live), db, v["text"], v["kb"])
        elif op == "gone" and live is not None:
            press = tg.press(CH, live)
            del tg.chats[CH][live]
            await show.edit_nav(press, db, f"g{step}", menu(f"g{step}"))
        elif op in ("parts", "new"):
            await show.show_parts(tg.says(CH), db, f"p{step}", menu(f"p{step}"), new=op == "new")
        elif op == "ask" and live is not None:
            await show.ask_here(tg.press(CH, live), db, state(), f"q{step}", "dev")
        elif op == "back":
            await tidy.cleanup_content(bot, db, Place(CH))
            await show.send_menu(tg.says(CH), db, f"b{step}", menu(f"b{step}"))
        elif op == "fin":
            await show.content_finisher(tg.says(CH), db, f"f{step}", "admin")
        elif op == "purge":
            # /start: история меню и живое меню вне её, затем уборка служебных
            await tidy.purge_menus(bot, db, Place(CH))
            await tidy.cleanup_content(bot, db, Place(CH))
            await show.send_menu(tg.says(CH), db, f"m{step}", menu(f"m{step}"))
        one_live(tg, db)


def test_not_modified_marker_matches_telegram_wording():
    assert show.NOT_MODIFIED in NOT_MODIFIED
