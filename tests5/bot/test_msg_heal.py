"""Правка сообщений по записям (`lists/msgs/heal`): вытесненный снимок — тем же действием, до ответа отправки;
отказы Telegram; 429 в действии и на такте; проход такта, темп чата и бота; две правки разом.

Цена ошибки: правка после ответа обработчику — человек нажимает только что показанную ссылку и получает «больше
не хранится»; снятые обе ссылки вместо одной — список больше не открыть; правка без клавиатуры — пропадают
«⏱ Продлить» и «Скрыть»; «not found», оставивший запись, — такт каждую ночь правит удалённое; 403, снявший отметку,
— ссылка отвечает «списка нет», будто подделана; сеть, снявшая запись, — ссылка так и умрёт; 429, которого ждёт
обработчик, — человек минутами смотрит на часики; две правки одного сообщения — лишний запрос под флуд-контроль.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

import pytest

from awgbot.bot.keyboards.common import hide_kept
from awgbot.bot.lists.msgs import heal
from awgbot.bot.place import Place
from awgbot.bot.store import expiry, nav
from awgbot.bot.store import msgs as records
from awgbot.bot.tg import pace as tg_pace
from awgbot.render.textfmt import rich as blocks
from tests5.bot import _chat
from tests5.bot._msgs import CHAT, EXTEND, HIDE, MENU, OTHER, T0, UTC3, Rig, kb_json


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.close()


async def _shown(rig, *pairs, markup=EXTEND, chat=CHAT) -> int:
    body = "⚠️ Не доставлено: Боря" + "".join(f" {rig.link(k, label, new=True)}" for label, k in pairs)
    return await rig.send(body, markup, chat)


ADMINS = frozenset({CHAT, OTHER, *range(7000, 7100)})


def says(chats):
    """Ответ агента о чатах администратора; `asked` — сколько раз спросили."""
    async def admins():
        admins.asked += 1
        return chats
    admins.asked = 0
    return admins


def _night(rig, now=None, admins=ADMINS):
    ask = admins if callable(admins) else says(admins)
    return rig.run(heal.nightly(rig.bot, rig.db, now=now or rig.now, tz=UTC3, admins=ask))


# ── вытеснение: правка тем же действием ──

async def test_the_51st_snapshot_edits_the_old_message_before_the_send_returns(rig):
    k1 = rig.snap()
    a = await _shown(rig, ("и ещё 27", k1))
    b = await rig.evict_first()
    names = [(n, m.message_id if n.startswith("edit") else None) for n, m in rig.tg.calls]
    assert names.index(("editMessageText", a)) > len(names) - 3, "правка не тем же действием"
    assert "list-snap-" not in rig.text(a) and rig.text(a).endswith("Боря и ещё 27")
    assert rig.kb(a) == EXTEND and rig.row(k1) == (0, "evicted") and rig.tg.has(CHAT, b)


async def test_the_51st_snapshot_edits_the_caption_of_an_old_photo(rig):
    k1 = rig.snap()
    cap = "📣 Не доставлено: Боря " + rig.link(k1, "и ещё 27", new=True)
    a = (await rig.run(rig.bot.send_photo(CHAT, "DUMMYPHOTO", caption=cap, reply_markup=EXTEND))).message_id
    await rig.evict_first()
    assert ("editMessageCaption", a) in rig.edits(a) and ("editMessageText", a) not in rig.edits(a)
    assert rig.text(a).endswith("Боря и ещё 27") and rig.kb(a) == EXTEND
    assert rig.rec(a).cap and rig.rec(a).keys == ()


async def test_of_two_links_only_the_dead_one_is_replaced(rig):
    k1, k2 = rig.snap(), rig.snap()
    a = await _shown(rig, ("и ещё 20", k1), ("и ещё 27", k2))
    await rig.evict_first()
    text = rig.text(a)
    assert f"-{k1}" not in text and f"-{k2}-n" in text
    assert rig.rec(a).keys == (k2,) and rig.rec(a).html == text and rig.row(k2) == (a, "")


async def test_nothing_dead_means_no_edit(rig):
    await _shown(rig, ("и ещё 27", rig.snap()))
    rig.fill(10)
    await rig.send("Новый итог " + rig.link(rig.snap()))
    assert rig.edits() == []


# ── отказы Telegram ──

async def test_not_found_drops_the_record_and_its_snapshots_without_a_mark(rig):
    k1, k2 = rig.snap(), rig.snap()
    a = await _shown(rig, ("и ещё 20", k1), ("и ещё 27", k2))
    rig.tg.refuse("editMessageText", _chat.NOT_FOUND_EDIT, mid=a)
    await rig.evict_first()
    assert rig.rec(a) is None and rig.row(k1) is None and rig.row(k2) is None


@pytest.mark.parametrize("err", [_chat.forbidden, _chat.CANT_EDIT, _chat.CHAT_NOT_FOUND])
async def test_a_final_refusal_drops_the_record_and_keeps_the_mark(rig, err):
    k1 = rig.snap()
    a = await _shown(rig, ("и ещё 27", k1))
    rig.tg.refuse("editMessageText", err, mid=a)
    await rig.evict_first()
    assert rig.rec(a) is None and rig.row(k1) == (0, "evicted")


@pytest.mark.parametrize("err", [_chat.network, _chat.server, _chat.unauthorized])
async def test_an_unreachable_telegram_keeps_the_record_and_the_next_tick_edits(rig, err):
    k1 = rig.snap()
    a = await _shown(rig, ("и ещё 27", k1))
    rig.tg.refuse("editMessageText", err, mid=a)
    await rig.evict_first()
    assert rig.rec(a).keys == (k1,) and "list-snap-" in rig.text(a)
    await _night(rig)
    assert "list-snap-" not in rig.text(a) and rig.rec(a).keys == ()


async def test_not_modified_counts_as_done_and_updates_the_record(rig):
    k1, k2 = rig.snap(), rig.snap()
    a = await _shown(rig, ("и ещё 20", k1), ("и ещё 27", k2))
    rig.tg.refuse("editMessageText", _chat.NOT_MODIFIED, mid=a)
    await rig.evict_first()
    rec = rig.rec(a)
    assert rec.keys == (k2,) and f"-{k1}" not in rec.html and f"-{k2}-n" in rec.html


# ── 429 в действии ──

async def test_429_in_an_action_does_not_wait_and_a_background_task_retries(rig):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.tg.refuse("editMessageText", _chat.flood(7), mid=a)
    t0 = rig.clk.now
    await rig.evict_first()
    assert len(rig.edits(a)) == 1 and "list-snap-" in rig.text(a) and rig.clk.now - t0 < 7
    await rig.settle()
    assert "list-snap-" not in rig.text(a) and rig.clk.now - t0 >= 7 and rig.rec(a).keys == ()


async def test_the_background_retry_waits_at_most_ten_minutes(rig):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.tg.refuse("editMessageText", _chat.flood(3600), mid=a)
    t0 = rig.clk.now
    await rig.evict_first()
    await rig.settle()
    assert "list-snap-" not in rig.text(a) and heal.RETRY_MAX_S == 600
    assert 600 <= rig.clk.now - t0 < 610


async def test_an_action_skips_a_message_waiting_for_its_429_retry(rig):
    a = await _shown(rig, ("и ещё 20", rig.snap()))
    b = await _shown(rig, ("и ещё 27", rig.snap()))
    heal._retry[(CHAT, a)] = 5
    rig.fill(50 - rig.live())
    rig.snap()
    await rig.send("Новый итог " + rig.link(rig.snap()))           # вытеснены оба
    assert rig.edits(a) == [] and "list-snap-" not in rig.text(b)


async def test_an_action_edits_at_most_three_messages_and_leaves_the_rest_to_the_tick(rig):
    shown = [await _shown(rig, (f"и ещё {i + 20}", rig.snap())) for i in range(5)]
    rig.fill(50 - rig.live())
    for _ in range(4):
        rig.snap()
    await rig.send("Новый итог " + rig.link(rig.snap()))
    edited = [m for m in shown if "list-snap-" not in rig.text(m)]
    assert len(edited) == heal.ACTION_MAX == 3
    assert all(rig.rec(m).keys for m in shown if m not in edited)
    await _night(rig)
    assert all("list-snap-" not in rig.text(m) for m in shown)


# ── две правки разом и правка обработчика во время правки ──

async def test_two_heals_of_a_chat_at_once_edit_the_message_once(rig):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.fill(50 - rig.live())
    rig.snap()                                                    # вытеснен, отправки ещё не было
    both = asyncio.gather(*(heal.heal_chat(rig.bot, rig.db, CHAT, now=rig.now, tz=UTC3, spawn=rig.spawn)
                            for _ in range(2)))
    assert sum(await rig.run(both)) == 1 and rig.edits(a) == [("editMessageText", a)]


async def test_two_ticks_at_once_edit_a_message_once_and_count_it_once(rig):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    later = datetime(2026, 11, 27, 0, 2, tzinfo=UTC3)              # срок снимка прошёл
    got = await rig.run(asyncio.gather(*(heal.nightly(rig.bot, rig.db, now=later, tz=UTC3, admins=says(ADMINS)) for _ in range(2))))
    assert len(rig.edits(a)) == 1 and sum(s["links"] for s in got) == 1


async def test_a_handler_edit_during_the_heal_edit_is_not_overwritten(rig, monkeypatch, caplog):
    rig.tg.date = T0 - timedelta(hours=25)
    mid = await rig.send("✅ Готово")
    real = rig.tg._editMessageReplyMarkup

    def meanwhile(m):
        out = real(m)
        records.put(rig.db, CHAT, mid, "", "📋 Свои сайты", kb_json(MENU), [], "✅ Сайт добавлен", now=rig.now)
        return out
    monkeypatch.setattr(rig.tg, "_editMessageReplyMarkup", meanwhile)
    with caplog.at_level(logging.INFO):
        await _night(rig)
    rec = rig.rec(mid)
    assert rec.kb == kb_json(MENU) and rec.note == "✅ Сайт добавлен"
    assert "запись изменилась во время правки" in caplog.text


async def test_a_link_edit_strips_the_note_too(rig):
    key = rig.snap()
    mid = await rig.send("📋 <b>Свои сайты</b>", MENU)
    note = "⚠️ Не добавлено: r0.example " + rig.link(key, "и ещё 7")
    records.put(rig.db, CHAT, mid, expiry.iso(T0), note + "\n\n📋 <b>Свои сайты</b>", None, [key], note, now=rig.now)
    await _night(rig, datetime(2026, 11, 27, 0, 2, tzinfo=UTC3))
    assert "list-snap-" not in rig.text(mid) and rig.rec(mid).note == "⚠️ Не добавлено: r0.example и ещё 7"


# ── проход такта ──

async def test_nothing_to_do_means_not_a_single_request_and_the_log_line_still(rig, caplog):
    await _shown(rig, ("и ещё 27", rig.snap()))
    n = len(rig.tg.calls)
    with caplog.at_level(logging.INFO):
        stats = await _night(rig)
    assert len(rig.tg.calls) == n and stats == {"expired": 0, "links": 0, "hide": 0, "deleted": 0, "later": 0}
    assert "lists: такт — истекло снимков 0" in caplog.text


async def test_expired_snapshots_become_marks_and_their_messages_are_edited(rig):
    k1 = rig.snap()
    a = await _shown(rig, ("и ещё 27", k1))
    stats = await _night(rig, datetime(2026, 11, 27, 0, 2, tzinfo=UTC3))
    assert stats["expired"] == 1 and stats["links"] == 1 and rig.row(k1) == (0, "expired")
    assert "list-snap-" not in rig.text(a)
    assert [[b.callback_data for b in r] for r in rig.kb(a).inline_keyboard] == [["ext:take:5"]]   # и «Скрыть» прочь


async def test_hide_older_than_23h30_is_taken_off_younger_stays_action_buttons_remain(rig):
    rig.tg.date = T0 - timedelta(hours=23, minutes=31)
    old = await rig.send("⏱ Подписка истекает", EXTEND)
    rig.tg.date = T0 - timedelta(hours=23, minutes=29)
    young = await rig.send("✅ Готово")
    stats = await _night(rig)
    assert stats["hide"] == 1 and [[b.callback_data for b in r] for r in rig.kb(old).inline_keyboard] == \
        [["ext:take:5"]]
    assert rig.kb(young) == HIDE and rig.rec(old) is None


async def test_a_message_needing_both_link_and_hide_gets_one_text_edit_with_the_new_keyboard(rig):
    k1 = rig.snap()
    a = await _shown(rig, ("и ещё 27", k1), markup=HIDE)
    await _night(rig, datetime(2026, 11, 27, 0, 2, tzinfo=UTC3))
    assert rig.edits(a) == [("editMessageText", a)] and rig.kb(a) is None and rig.rec(a) is None


async def test_a_hundred_recipients_get_one_edit_each_at_the_bot_pace(rig):
    rig.tg.date = T0 - timedelta(hours=25)
    mids = [await rig.send("✅ Готово", HIDE, 7000 + i) for i in range(100)]
    n = len(rig.tg.calls)
    await _night(rig)
    starts = sorted(rig.tg.when[n:])
    assert sorted(m.message_id for _, m in rig.tg.calls[n:]) == sorted(mids)
    assert all(b - a >= 1 / 20 - 1e-9 for a, b in zip(starts, starts[1:]))


async def test_edits_in_one_chat_wait_a_second_apart(rig):
    rig.tg.date = T0 - timedelta(hours=25)
    for _ in range(3):
        await rig.send("✅ Готово")
    n = len(rig.tg.calls)
    await _night(rig)
    starts = rig.tg.when[n:]
    assert len(starts) == 3 and all(b - a >= 1.0 - 1e-9 for a, b in zip(starts, starts[1:]))


@pytest.mark.parametrize("asked, waited", [(3600, heal.WAIT_429_S), (5, 5)])
async def test_429_on_the_tick_waits_at_most_a_minute_and_goes_on(rig, asked, waited):
    rig.tg.date = T0 - timedelta(hours=25)
    a = await rig.send("✅ Готово")
    rig.tg.refuse("editMessageReplyMarkup", _chat.flood(asked), mid=a)
    t0 = rig.clk.now
    stats = await _night(rig)
    assert stats["hide"] == 1 and rig.kb(a) is None and waited <= rig.clk.now - t0 < waited + 2


async def test_a_second_429_leaves_the_rest_of_the_chat_for_later_and_other_chats_go_on(rig):
    rig.tg.date = T0 - timedelta(hours=25)
    a, b = await rig.send("✅ 1"), await rig.send("✅ 2")
    c = await rig.send("✅ 3", HIDE, OTHER)
    rig.tg.refuse("editMessageReplyMarkup", _chat.flood(5), mid=a, times=2)
    stats = await _night(rig)
    assert stats["later"] == 2 and stats["hide"] == 1
    assert rig.kb(a) == HIDE and rig.kb(b) == HIDE and rig.kb(c, OTHER) is None


async def test_the_tick_sweeps_records_idle_for_90_days(rig, caplog):
    mid = await rig.send("✅ Готово")
    records.drop_note(rig.db, CHAT, mid, now=rig.now)
    with caplog.at_level(logging.INFO):
        await _night(rig, T0 + timedelta(days=91))
    assert rig.rec(mid) is None and "снято записей сообщений без дела: 1" in caplog.text


# ── «Скрыть» старше суток: у администратора — кнопка, у остальных — сообщение ──

NOBODY: frozenset[int] = frozenset()


def _aged(rig, hours: float = 25) -> None:
    """Отправленному следом — столько часов."""
    rig.tg.date = T0 - timedelta(hours=hours)


async def test_an_aged_message_leaves_the_chat_of_anyone_but_the_admin(rig):
    _aged(rig)
    key = rig.snap(OTHER)
    his = await rig.send("Итог " + rig.link(key), EXTEND, OTHER)
    mine = await rig.send("✅ Готово")
    ask = says(frozenset({CHAT}))
    stats = await _night(rig, admins=ask)
    assert not rig.tg.has(OTHER, his), "кнопка действия над «Скрыть» сообщения не держит"
    assert rig.rec(his, OTHER) is None and rig.row(key) is None
    assert rig.tg.has(CHAT, mine) and rig.kb(mine) is None
    assert (stats["deleted"], stats["hide"], stats["later"], ask.asked) == (1, 1, 0, 1)


async def test_what_is_left_to_the_person_loses_only_the_button_in_any_chat(rig):
    _aged(rig)
    his, mine = await rig.send("Объявление", hide_kept(), OTHER), await rig.send("Объявление", hide_kept())
    usual = await rig.send("✅ Готово", HIDE, OTHER)
    stats = await _night(rig, admins=frozenset({CHAT}))
    assert rig.tg.has(OTHER, his) and rig.kb(his, OTHER) is None and rig.kb(mine) is None
    assert not rig.tg.has(OTHER, usual) and (stats["deleted"], stats["hide"]) == (1, 2)


async def test_a_young_message_stays_with_its_button_and_nobody_asks_the_agent(rig):
    _aged(rig, 23)
    mid = await rig.send("✅ Готово")
    ask = says(NOBODY)
    stats = await _night(rig, admins=ask)
    assert rig.kb(mid) == HIDE and stats["deleted"] == 0 and ask.asked == 0


async def test_an_aged_message_with_a_dead_link_is_deleted_not_edited(rig):
    key = rig.snap()
    mid = await _shown(rig, ("и ещё 27", key))
    stats = await _night(rig, datetime(2026, 11, 27, 0, 2, tzinfo=UTC3), admins=NOBODY)
    assert not rig.tg.has(CHAT, mid) and rig.edits(mid) == [] and rig.row(key) is None
    assert (stats["deleted"], stats["links"]) == (1, 0)


async def test_a_deleted_live_menu_is_no_longer_the_live_one(rig):
    _aged(rig)
    mid = await rig.send("✅ Готово")
    nav.touch(rig.db, Place(CHAT), mid)
    nav.touch(rig.db, Place(OTHER), mid)
    await _night(rig, admins=NOBODY)
    assert nav.live(rig.db, Place(CHAT)) is None and nav.live(rig.db, Place(OTHER)) == mid


async def test_what_telegram_no_longer_deletes_loses_the_button_alone(rig):
    _aged(rig, 72)
    mid = await rig.send("⏱ Подписка истекает", EXTEND)
    rig.tg.stuck.add((CHAT, mid))
    stats = await _night(rig, admins=NOBODY)
    assert [[b.callback_data for b in r] for r in rig.kb(mid).inline_keyboard] == [["ext:take:5"]]
    assert rig.rec(mid) is None and (stats["deleted"], stats["hide"]) == (0, 1)


async def test_a_message_the_person_deleted_himself_is_forgotten(rig):
    _aged(rig)
    key = rig.snap()
    mid = await rig.send("Итог " + rig.link(key))
    del rig.tg.chats[CHAT][mid]
    stats = await _night(rig, admins=NOBODY)
    assert rig.rec(mid) is None and rig.row(key) is None and stats["deleted"] == 0
    assert rig.edits(mid) == [], "сообщения нет — кнопку снимать не с чего"


@pytest.mark.parametrize("err", [_chat.network, _chat.server])
async def test_a_delete_that_did_not_reach_telegram_is_repeated(rig, err):
    _aged(rig)
    mid = await rig.send("✅ Готово")
    rig.tg.refuse("deleteMessage", err, mid=mid)
    assert (await _night(rig, admins=NOBODY))["later"] == 1 and rig.kb(mid) == HIDE and rig.rec(mid) is not None
    assert (await _night(rig, admins=NOBODY))["deleted"] == 1 and not rig.tg.has(CHAT, mid)


async def test_a_429_on_the_delete_waits_and_deletes(rig):
    _aged(rig)
    mid = await rig.send("✅ Готово")
    rig.tg.refuse("deleteMessage", _chat.flood(5), mid=mid)
    t0 = rig.clk.now
    assert (await _night(rig, admins=NOBODY))["deleted"] == 1
    assert not rig.tg.has(CHAT, mid) and rig.clk.now - t0 >= 5


async def test_whose_chat_is_unknown_nothing_aged_is_touched_until_the_retry(rig):
    """Агент не ответил: у администратора сообщение пропало бы, у прочих — осталось бы без «Скрыть» навсегда."""
    _aged(rig)
    plain = await rig.send("✅ Готово")
    n = len(rig.tg.calls)
    stats = await _night(rig, admins=says(None))
    assert len(rig.tg.calls) == n and rig.kb(plain) == HIDE and (stats["later"], stats["hide"]) == (1, 0)
    assert (await _night(rig, admins=NOBODY))["deleted"] == 1


async def test_whose_chat_is_unknown_a_dead_link_is_still_replaced(rig):
    mid = await _shown(rig, ("и ещё 27", rig.snap()))
    late = datetime(2026, 11, 27, 0, 2, tzinfo=UTC3)
    stats = await _night(rig, late, admins=says(None))
    assert "list-snap-" not in rig.text(mid) and rig.kb(mid) == EXTEND
    assert (stats["links"], stats["hide"], stats["later"]) == (1, 0, 1)
    assert (await _night(rig, late, admins=NOBODY))["deleted"] == 1


async def test_a_link_edit_in_an_action_leaves_the_aged_button_to_the_tick(rig):
    """Снятая в действии кнопка оставила бы сообщение в чате навсегда: такт узнаёт свои по «Скрыть»."""
    _aged(rig)
    mid = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.tg.date = T0
    await rig.evict_first()
    assert "list-snap-" not in rig.text(mid) and rig.kb(mid) == EXTEND
    assert (await _night(rig, admins=NOBODY))["deleted"] == 1 and not rig.tg.has(CHAT, mid)


# ── запись снята или изменилась во время правки ──

def _during(rig, monkeypatch, name, mid, act):
    """Подставная правка `name`: сообщение поправлено, затем — `act()` (то, что случилось в чате за время правки)."""
    real = getattr(rig.tg, "_" + name)

    def meanwhile(m):
        out = real(m)
        if m.message_id == mid:
            act()
        return out
    monkeypatch.setattr(rig.tg, "_" + name, meanwhile)


async def test_a_record_dropped_during_the_heal_edit_is_not_brought_back(rig, monkeypatch, caplog):
    k1, k2 = rig.snap(), rig.snap()
    a = await _shown(rig, ("и ещё 20", k1), ("и ещё 27", k2))
    _during(rig, monkeypatch, "editMessageText", a, lambda: records.forget(rig.db, CHAT, a, False))
    with caplog.at_level(logging.INFO):
        await rig.evict_first()
    assert rig.edits(a) == [("editMessageText", a)] and "list-snap-" in rig.text(a)
    assert rig.rec(a) is None and rig.row(k2) == (0, ""), "снимок привязан к удалённому сообщению"
    assert "запись изменилась во время правки" in caplog.text
    b = await rig.send("Итог " + rig.link(k2))
    assert rig.row(k2) == (b, "")


@pytest.mark.parametrize("drop", [False, True])
async def test_hide_pressed_during_the_heal_edit_leaves_no_ghost_record(rig, monkeypatch, drop):
    rig.tg.date = T0 - timedelta(hours=25)
    key = rig.snap()
    mid = await rig.send("Итог " + rig.link(key))
    _during(rig, monkeypatch, "editMessageReplyMarkup", mid, lambda: records.forget(rig.db, CHAT, mid, drop))
    await _night(rig)
    assert rig.edits(mid) == [("editMessageReplyMarkup", mid)]
    assert rig.rec(mid) is None and rig.row(key) == (None if drop else (0, ""))


# ── правка в действии: первый 429 или сбой связи останавливает чат ──

async def _three_dead(rig) -> list[int]:
    shown = [await _shown(rig, (f"и ещё {i + 20}", rig.snap())) for i in range(3)]
    rig.fill(50 - rig.live())
    for _ in range(3):
        rig.snap()
    return shown


def _heal_chat(rig):
    return rig.run(heal.heal_chat(rig.bot, rig.db, CHAT, now=rig.now, tz=UTC3, spawn=rig.spawn))


async def test_the_first_429_in_an_action_stops_the_chat_and_one_retry_is_set(rig):
    a, b, c = await _three_dead(rig)
    rig.tg.refuse("editMessageText", _chat.flood(7), mid=a)
    assert await _heal_chat(rig) == 0
    assert rig.edits() == [("editMessageText", a)] and len(rig.tasks) == 1
    assert all(rig.rec(m).keys for m in (a, b, c))
    await rig.settle()
    assert "list-snap-" not in rig.text(a) and rig.rec(b).keys and rig.rec(c).keys


async def test_a_network_failure_in_an_action_stops_the_chat_without_a_retry(rig):
    a, b, c = await _three_dead(rig)
    rig.tg.refuse("editMessageText", _chat.network, mid=a)
    assert await _heal_chat(rig) == 0
    assert rig.edits() == [("editMessageText", a)] and not rig.tasks and heal._retry == {}
    assert all(rig.rec(m).keys and "list-snap-" in rig.text(m) for m in (a, b, c))


async def test_an_action_edit_without_a_retry_spawner_is_refused_before_any_request(rig):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.fill(50 - rig.live())
    rig.snap()
    n = len(rig.tg.calls)
    with pytest.raises(ValueError):
        await rig.run(heal.heal_one(rig.bot, rig.db, CHAT, a, now=rig.now, tz=UTC3, in_action=True))
    assert len(rig.tg.calls) == n and heal._retry == {} and "list-snap-" in rig.text(a)


# ── темп в действии ──

async def test_an_action_edit_waits_for_the_chat_pace(rig):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.fill(50 - rig.live())
    rig.snap()
    await rig.run(rig.pace.turn(CHAT))                            # недавний запрос в этом чате
    t0 = rig.clk.now
    await _heal_chat(rig)
    assert rig.edits(a) == [("editMessageText", a)] and rig.tg.when[-1] >= t0 + tg_pace.CHAT_S - 1e-9


async def test_the_hide_age_edit_waits_for_the_chat_pace(rig):
    rig.tg.date = T0 - timedelta(hours=72)
    mid = await rig.send("📋 <b>Свои сайты</b>", MENU)
    await rig.run(rig.pace.turn(CHAT))
    t0 = rig.clk.now
    await rig.run(rig.bot.edit_message_reply_markup(chat_id=CHAT, message_id=mid, reply_markup=HIDE))
    assert [n for n, _ in rig.edits(mid)] == ["editMessageReplyMarkup"] * 2 and rig.kb(mid) is None
    assert rig.tg.when[-1] >= t0 + tg_pace.CHAT_S - 1e-9


async def test_the_background_retry_takes_its_turn_in_the_chat_pace(rig):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.fill(50 - rig.live())
    rig.snap()
    rig.tg.refuse("editMessageText", _chat.flood(1), mid=a)
    await _heal_chat(rig)
    first = rig.tg.when[-1]
    await rig.run(rig.pace.turn(CHAT))                            # чат занят к моменту повтора
    booked = rig.clk.now
    await rig.settle()
    assert len(rig.edits(a)) == 2 and "list-snap-" not in rig.text(a)
    assert rig.tg.when[-1] >= max(first + 1, booked + tg_pace.CHAT_S) - 1e-9


async def test_eight_chats_on_the_tick_keep_at_most_the_window_in_work(rig, monkeypatch):
    rig.tg.date = T0 - timedelta(hours=25)
    for i in range(8):
        await rig.send("✅ Готово", HIDE, 7000 + i)
    real = rig.tg.make_request
    busy, peak = [0], [0]

    async def slow(bot, method, timeout=None):
        busy[0] += 1
        peak[0] = max(peak[0], busy[0])
        try:
            await rig.clk.sleep(5)
            return await real(bot, method, timeout)
        finally:
            busy[0] -= 1
    monkeypatch.setattr(rig.tg, "make_request", slow)
    stats = await _night(rig)
    assert stats["hide"] == 8 and peak[0] == heal.WINDOW == tg_pace.WINDOW


async def test_a_second_429_in_the_background_retry_ends_it_and_the_next_action_edits(rig):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.fill(50 - rig.live())
    rig.snap()
    rig.tg.refuse("editMessageText", _chat.flood(3), mid=a, times=2)
    await _heal_chat(rig)
    await rig.settle()
    assert len(rig.edits(a)) == 2 and heal._retry == {} and not rig.tasks
    assert "list-snap-" in rig.text(a)
    assert await _heal_chat(rig) == 1
    assert len(rig.edits(a)) == 3 and "list-snap-" not in rig.text(a)


@pytest.mark.parametrize("err", [
    "Bad Request: DUMMY can't be edited",
    lambda m: _chat.TelegramForbiddenError(m, "Forbidden: DUMMY"),
])
async def test_the_journal_carries_the_class_of_a_refusal_not_its_text(rig, err, caplog):
    a = await _shown(rig, ("и ещё 27", rig.snap()))
    rig.tg.refuse("editMessageText", err, mid=a)
    with caplog.at_level(logging.INFO):
        await rig.evict_first()
    assert rig.rec(a) is None and "не поправить" in caplog.text and "DUMMY" not in caplog.text


# ── богатое сообщение ──

async def test_a_dead_door_of_a_rich_message_becomes_its_label_and_the_message_stays_rich(rig):
    """Снятая ссылка — последняя кнопка в тексте: по новому телу богатое от обычного уже не отличить."""
    key = rig.snap()
    mid = await rig.send_rich(blocks.head("a") + blocks.para(rig.door(key, "b")), EXTEND)
    await rig.evict_first()
    assert rig.edits(mid) == [("editMessageText", mid)]
    assert rig.text(mid) == blocks.head("a") + blocks.para("b") and rig.tg.chats[CHAT][mid]["rich"]
    assert rig.kb(mid) == EXTEND


async def test_a_plain_message_with_a_dead_link_stays_plain(rig):
    key = rig.snap()
    mid = await rig.send(rig.link(key, "b"), EXTEND)
    await rig.evict_first()
    assert rig.text(mid) == "b" and not rig.tg.chats[CHAT][mid]["rich"]
