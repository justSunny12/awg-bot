"""Сбои посреди рассылки объявления и черновик, который Telegram не принял.

Пауза Telegram и обрыв сети у одного адресата не мешают прочим, ему — один повтор в конце; не помогло — в отчёте он
недоставленный. Неизвестный исход начисления закрывает черновик, отказ чтения — нет: ничего не исполнено. Разметка,
которую Telegram отверг, — тот же шаг с причиной, присланное остаётся в чате. Картинки: проверка одна на пачку, прежний
альбом уходит, разосланный остаётся следом. Длиннее предела — шаг текста с причиной, отправить нечем.

Цена ошибки: из-за одного чата объявление не доходит остальным; отчёт называет заблокировавшим того, у кого моргнула
сеть; черновик пропадает от отказа чтения; дни начислены второй раз; каждому адресату уходит то, что Telegram отвергнет.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from aiogram import Bot

from awgbot.agent.subscription.model import DaysAdded
from awgbot.bot import dialog, errors
from awgbot.bot.broadcast import memo
from awgbot.bot.callbacks import BroadcastCB, HideKeepCB
from awgbot.bot.handlers.admin.broadcast import send
from awgbot.bot.place import Place
from awgbot.bot.tg import pace as tg_pace
from awgbot.render.broadcast import announcement as notice
from awgbot.render.broadcast import draft as draft_words
from awgbot.render.broadcast import send as send_words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import fail
from tests5.bot import _live
from tests5.bot._entry import entry
from tests5.bot.broadcast._stand import (FOREVER, KS, MAIN, MID, UID, WHO, answers, body, calls, chat_of, delivering,
                                         dispatcher, fsm, gone, live, plan, press, say, section, shown, to)
from tests5.bot.broadcast.test_flow import BACK, NEXT, SEND, WEEK, ready
from tests5.kit.tg import Tg, bad, forbidden, net, ok, retry

HERS, FOREVERS = chat_of(10 * KS), chat_of(10 * FOREVER)


@pytest.fixture(autouse=True)
def slept(monkeypatch) -> list[float]:
    """Темп без часов: паузы записаны, а не прожиты; превью после картинки — сразу."""
    out: list[float] = []
    now = [0.0]

    async def sleep(seconds: float) -> None:
        now[0] += seconds
        out.append(seconds)
    pace = tg_pace.Pace(clock=lambda: now[0], sleep=sleep)
    monkeypatch.setattr(tg_pace, "of", lambda bot: pace)
    monkeypatch.setattr(memo, "SETTLE_S", 0)
    return out


def _failing(chat: int, reply: Any, times: int) -> Any:
    """Чату `chat` первые `times` отправок — отказ `reply`, прочим и после — доставка."""
    left = [times]
    deliver = delivering()

    async def answer(tg: Any, bot: Any, method: Any) -> Any:
        if int(method.chat_id) == chat and left[0] > 0:
            left[0] -= 1
            return await reply(tg, bot, method)
        return await deliver(tg, bot, method)
    return answer


def _report(s: Any) -> str:
    return next(x for x in reversed(shown(s)) if "✅" in x)


@pytest.mark.parametrize("trouble", [retry(int(tg_pace.NET_HIGH_S)), net(connect=True)], ids=["429", "network"])
@pytest.mark.parametrize(("times", "delivered"), [(1, 2), (9, 1)], ids=["passes", "stays"])
async def test_a_trouble_of_one_chat_is_repeated_once_after_the_others(sockdir, slept, trouble, times, delivered):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, FOREVER)
        s.tg.reset("sendMessage").on("sendMessage", _failing(HERS, trouble, times))
        s.tg.sent.clear()
        await press(s, dp, SEND)
        order = [int(m.chat_id) for m in calls(s, "sendMessage") if int(m.chat_id) != UID]
        assert order.count(HERS) == 2 and order.count(FOREVERS) == 1 and order[-1] == HERS
        assert sum(slept) >= tg_pace.NET_LOW_S, "повтор — после паузы"
        lost = send_words.Missed([] if delivered == 2 else [(KS, "Ксюша")])
        # адресатов трое: держатель устройства Ксюши — третий
        want = send_words.report([(KS, "Ксюша"), (FOREVER, "Вечный")], True, delivered + 1, send_words.Missed(), lost,
                                 send_words.kept("Привет"))
        assert _report(s) == want


async def test_a_failed_read_before_the_extension_keeps_the_draft(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        fakes.people.reset("recipients").refuse("recipients", "timeout")
        await press(s, dp, SEND)
        assert fakes.sub.calls_of("days_add") == [] and to(s, HERS) == []
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{memo.KIND}:0", "ничего не исполнено — повтор возможен"


@pytest.mark.parametrize(("name", "data"), [("unavailable", {"why": "closed"}), ("failed", {"why": "interrupted"})])
async def test_an_unknown_outcome_of_the_extension_never_repeats_it(sockdir, monkeypatch, name, data):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        fakes.sub.reset("days_add").refuse("days_add", name, data)
        if name == "unavailable":
            # закрытое соединение собирает сам бот: отказ агента с тем же именем нёс бы звено
            monkeypatch.setattr(errors, "kind_of", lambda e: "agent")
        await press(s, dp, SEND)
        fakes.sub.reset("days_add").answer_with("days_add", lambda profiles, days: DaysAdded(plan=[plan(p, days) for p in profiles]))
        await press(s, dp, SEND)
        assert len(fakes.sub.calls_of("days_add")) == 1 and to(s, HERS) == []


@pytest.mark.parametrize(("said", "long"), [("can't parse entities", False), ("message is too long", True)])
async def test_a_text_telegram_refused_is_the_same_step_with_the_reason_below_what_was_sent(sockdir, said, long):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        s.tg.reset("editMessageText").on("editMessageText", bad(f"Bad Request: {said}"))
        s.tg.reset("sendRichMessage").on("sendRichMessage", bad(f"Bad Request: {said}"), delivering())
        s.tg.sent.clear()
        await say(s, dp, "ещё")
        sent = s._mid
        assert rich.para(fail(draft_words.refused(long))) in shown(s)[-1]
        assert await live(s) != MID and MID in gone(s) and sent not in gone(s), "присланное остаётся — его правят"
        s.tg.reset("editMessageText").on("editMessageText", ok(True))
        await press(s, dp, SEND, await live(s))
        assert to(s, HERS) == [], "непроверенное не уходит"
        await say(s, dp, "снова")
        assert sent in gone(s) and "снова" in shown(s)[-1]


# ── картинки ─────────────────────────────────────────────────────────────────

def _photo(file_id: str, caption: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"photo": [{"file_id": file_id, "file_unique_id": file_id, "width": 1, "height": 1}]}
    return {**out, "caption": caption} if caption else out


async def _settled() -> None:
    """Все отложенные превью собраны."""
    while tasks := [t for t in asyncio.all_tasks() if t.get_name().startswith("bc-check")]:
        await asyncio.gather(*tasks, return_exceptions=True)


async def _pictures(s: Any, dp: Any, *files: str, caption: str | None = None) -> None:
    for i, f in enumerate(files):
        await say(s, dp, None, _photo(f, caption if i == 0 else None))
    await _settled()


async def test_an_album_gives_one_check_below_it_and_goes_to_people_as_an_album(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        s.tg.sent.clear()
        await _pictures(s, dp, "a", "b", caption="подпись")
        (album,) = calls(s, "sendMediaGroup")
        assert [m.media for m in album.media] == ["a", "b"] and album.media[0].caption == "подпись"
        ids, menu = (await fsm(s, dp).get_data())[memo.ALBUM], await live(s)
        assert MID in gone(s) and menu is not None and menu > max(ids), "меню — под альбомом"
        s.tg.sent.clear()
        await press(s, dp, SEND, menu)
        assert [[m.media for m in one.media] for one in to(s, HERS)] == [["a", "b"]]
        assert ids and not set(ids) & set(gone(s)), "разосланный альбом — след, а не служебное"
        assert "<blockquote" not in _report(s)


async def test_the_same_album_is_not_sent_again_and_leaves_with_the_way_to_the_marks(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        await _pictures(s, dp, "a", "b")
        ids, menu = (await fsm(s, dp).get_data())[memo.ALBUM], await live(s)
        s.tg.sent.clear()
        await press(s, dp, BroadcastCB(action="days"), menu)
        await press(s, dp, WEEK, menu)
        assert calls(s, "sendMediaGroup") == [] and gone(s) == [] and await live(s) == menu
        await press(s, dp, BACK, menu)
        assert gone(s) == ids


async def test_pictures_that_come_all_at_once_give_one_preview_with_all_of_them(sockdir, monkeypatch):
    came = asyncio.Event()
    monkeypatch.setattr(memo, "settle", came.wait)         # пауза кончается, когда пришла вся пачка
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        s.tg.sent.clear()
        await asyncio.gather(*(say(s, dp, None, _photo(f)) for f in ("a", "b", "c")))
        came.set()
        await _settled()
        (album,) = calls(s, "sendMediaGroup")
        assert sorted(m.media for m in album.media) == ["a", "b", "c"]


async def test_the_next_piece_takes_the_previous_album_and_the_pieces_away(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        await _pictures(s, dp, "a", "b")
        ids, menu = (await fsm(s, dp).get_data())[memo.ALBUM], await live(s)
        s.tg.sent.clear()
        await say(s, dp, "текст")
        assert set(gone(s)) == {*ids, menu, s._mid}
        assert calls(s, "sendMediaGroup")[0].media[0].caption == "текст"


async def test_pictures_over_the_album_are_said_and_not_taken(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        await _pictures(s, dp, *(f"f{i}" for i in range(12)))
        assert len(calls(s, "sendMediaGroup")[-1].media) == 10
        assert "уйдут первые 10" in shown(s)[-1]


# ── пределы ──────────────────────────────────────────────────────────────────

async def test_a_picture_after_a_long_text_changes_the_limit_of_the_draft(sockdir):
    text = "ж" * (notice.limit(True, False) + 1)
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, text=text)
        s.tg.sent.clear()
        await _pictures(s, dp, "a")
        long = draft_words.too_long(len(text), notice.limit(True, False), True)
        assert rich.para(fail(long)) in shown(s)[-1] and calls(s, "sendPhoto") == []
        await press(s, dp, SEND)
        assert answers(s)[-1] == (send_words.CHANGED, True)
        assert to(s, HERS) == [] and (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{memo.KIND}:0"


async def test_the_length_is_counted_as_telegram_counts_it(sockdir):
    text = "🙂" * (notice.limit(False, False) // 2 + 1)
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, text=text)
        assert rich.para(fail(draft_words.too_long(2 * len(text), notice.limit(False, False), False))) in shown(s)[-1]


async def test_the_longest_text_is_checked_and_goes_as_it_is(sockdir):
    text = "ж" * notice.limit(False, False)
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, text=text)
        assert text in shown(s)[-1]
        await press(s, dp, SEND)
        assert [m.text for m in to(s, HERS)] == [text]


async def test_people_keep_the_announcement_when_its_button_expires(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        await press(s, dp, SEND)
        (hers,) = to(s, HERS)
        assert [b.callback_data for row in hers.reply_markup.inline_keyboard for b in row] == [HideKeepCB().pack()]


# ── начислено, а показ или рассылка сорвались ────────────────────────────────

@pytest.mark.parametrize("method", ["editMessageText", "sendRichMessage"])
async def test_after_the_extension_the_report_comes_whatever_happens_to_the_progress(sockdir, method):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        blink = (net(connect=True), delivering()) if method == "sendRichMessage" else (net(connect=True),)
        s.tg.reset(method).on(method, *blink)
        await press(s, dp, SEND)
        assert len(fakes.sub.calls_of("days_add")) == 1 and len(to(s, HERS)) == 1 and "✅" in _report(s)


async def test_the_report_is_repeated_when_the_net_blinks(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        s.tg.reset("sendRichMessage").on("sendRichMessage", _failing(UID, net(connect=True), 3))   # ход и две попытки отчёта
        s.tg.sent.clear()
        await press(s, dp, SEND)
        assert [body(m) for m in calls(s, "sendRichMessage")].count(_report(s)) == 3


async def test_the_progress_of_an_extension_says_the_days_are_already_given(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        await press(s, dp, SEND)
        assert "Подписка уже продлена на 7 дней" in next(x for x in shown(s) if send_words.SENDING in x)


async def test_an_unknown_outcome_says_that_nothing_was_sent(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, ext=True)
        fakes.sub.reset("days_add").refuse("days_add", "timeout")
        await press(s, dp, SEND)
        assert shown(s)[-1] == MAIN and answers(s)[-1] == (send_words.UNSURE, True)


async def test_a_dead_channel_is_not_asked_for_everyone(slept):
    tg = Tg().on("sendMessage", net(connect=True))
    pace = tg_pace.of(None)  # type: ignore[arg-type]
    many = {n: "x" for n in range(20)}
    places = {n: (Place(100 + n),) for n in many}
    assert await send.deliver(Bot(_live.TOKEN, session=tg), places, many, []) == send.Delivery(set(), set())
    assert len(tg.sent) == 2 * send.DOWN_AFTER and pace.clock() < 5 * tg_pace.NET_HIGH_S


@pytest.mark.parametrize("people", [60, 20], ids=["round-longer", "pause-longer"])
async def test_the_pause_counts_from_the_refusal_and_not_from_the_end_of_the_round(slept, people):
    tg = Tg().on("sendMessage", _failing(100, retry(40), 1))
    many = {n: "x" for n in range(people)}
    places = {n: (Place(100 + n),) for n in many}
    pace = tg_pace.of(None)  # type: ignore[arg-type]
    pace.chat_s, pace.step = 0.0, 1.0                    # проход длится минуту: пауза в 40 с за него проходит, за треть — нет
    assert await send.deliver(Bot(_live.TOKEN, session=tg), places, many, []) == send.Delivery(set(many), set())
    assert 40 <= pace.clock() <= max(40, people) + 2


async def test_a_person_with_two_chats_is_reached_by_either(slept):
    tg = Tg().on("sendMessage", _failing(100, bad("Bad Request: DUMMY"), 9))
    assert await send.deliver(Bot(_live.TOKEN, session=tg), {1: (Place(100), Place(101))}, {1: "x"}, []) == send.Delivery({1}, set())


@pytest.mark.parametrize(("first", "second", "dead"), [
    (forbidden(), forbidden("Forbidden: user is deactivated"), {1}), (forbidden(), net(connect=True), set()),
    (forbidden(), bad("Bad Request: chat not found"), set()),
    (forbidden("Forbidden: bot can't initiate conversation with a user"), forbidden(), set())],
    ids=["both-blocked", "one-without-net", "one-not-found", "one-never-started"])
async def test_only_a_person_with_every_chat_closed_is_not_worth_a_repeat(slept, first, second, dead):
    async def answer(tg: Any, bot: Any, method: Any) -> Any:
        return await (first if int(method.chat_id) == 100 else second)(tg, bot, method)
    tg = Tg().on("sendMessage", answer)
    got = await send.deliver(Bot(_live.TOKEN, session=tg), {1: (Place(100), Place(101)), 2: (), 3: None},
                             {1: "x", 2: "x", 3: "x"}, [])
    assert got == send.Delivery(set(), dead)


async def test_a_chat_found_closed_by_the_repeat_is_not_worth_another(slept):
    tg = Tg().on("sendMessage", net(connect=True), forbidden())
    got = await send.deliver(Bot(_live.TOKEN, session=tg), {1: (Place(100),)}, {1: "x"}, [])
    assert len(tg.sent) == 2 and got == send.Delivery(set(), {1})


def test_the_two_reasons_are_two_lines_and_a_repeat_after_an_extension_is_without_it():
    one = [(KS, "Ксюша")]
    dead, lost = send_words.Missed(one), send_words.Missed([(FOREVER, "Вечный")])
    for days in (None, 7):
        both = send_words.report(one, False, 0, dead, lost, days=days).split("</p>")[:-1]
        assert len(both) == 3 and "Ксюша" in both[1] and "Вечный" in both[2]
        assert ("без продления" in both[2]) == (days is not None)
        assert send_words.report(one, False, 1, send_words.Missed(), send_words.Missed(), days=days).count("</p>") == 1


@pytest.mark.parametrize("trouble", [retry(int(tg_pace.NET_HIGH_S)), net(connect=False)], ids=["429", "network"])
async def test_an_album_is_repeated_like_a_text(slept, trouble):
    tg = Tg().on("sendMediaGroup", _failing(100, trouble, 1))
    assert await send.deliver(Bot(_live.TOKEN, session=tg), {1: (Place(100),)}, {1: "x"}, ["a", "b"]) == send.Delivery({1}, set())
    assert len(tg.sent) == 2


# ── черновик меняется, пока превью собирается ────────────────────────────────

async def test_the_old_check_does_not_send_what_it_has_not_shown_and_shows_it(sockdir, monkeypatch):
    monkeypatch.setattr(memo, "SETTLE_S", 60)
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        await say(s, dp, None, _photo("a"))
        await press(s, dp, SEND)
        assert answers(s)[-1] == (send_words.CHANGED, True) and to(s, HERS) == []
        assert len(calls(s, "sendPhoto")) == 1 and not [t for t in asyncio.all_tasks() if t.get_name().startswith("bc-check")]
        await press(s, dp, SEND, await live(s))
        assert [m.photo for m in to(s, HERS)] == ["a"]


async def test_a_piece_that_comes_while_the_draft_is_being_sent_is_not_its_part(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        state = fsm(s, dp)
        assert await dialog.take(state, memo.KIND) is not None
        s.tg.sent.clear()
        await say(s, dp, "поправка")
        assert (await state.get_data())[memo.TEXT] == "Привет" and shown(s) == []


async def test_a_refused_read_of_a_late_check_is_the_step_with_the_reason_and_the_picture_is_kept(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        fakes.people.reset("recipients").refuse("recipients", "timeout")
        await _pictures(s, dp, "a")
        assert rich.para(errors.line("timeout")) in shown(s)[-1]
        assert (await fsm(s, dp).get_data())[memo.PHOTOS] == ["a"]


async def test_a_check_already_being_sent_is_not_cut_and_nothing_is_left_behind(sockdir, monkeypatch):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        entered, go = asyncio.Event(), asyncio.Event()
        deliver = delivering()

        async def slow(tg: Any, bot: Any, method: Any) -> Any:
            entered.set()
            await go.wait()
            return await deliver(tg, bot, method)
        s.tg.reset("sendPhoto").on("sendPhoto", slow)
        await say(s, dp, None, _photo("a"))
        await entered.wait()
        tried, cancel_show = asyncio.Event(), memo.cancel_show

        def cancel(chat: int) -> None:
            cancel_show(chat)
            tried.set()
        monkeypatch.setattr(memo, "cancel_show", cancel)
        second = asyncio.ensure_future(say(s, dp, None, _photo("b")))
        await tried.wait()                               # второй кусок отменяет показ, пока альбом в пути
        go.set()
        await second
        await _settled()
        alive = [m for t in ("sendPhoto", "sendMediaGroup") for m in calls(s, t)]
        ids = (await fsm(s, dp).get_data())[memo.ALBUM]
        first = min(ids) - 2                             # фото, меню под ним, затем второй альбом
        assert len(alive) == 2 and first in gone(s) and not set(gone(s)) & set(ids), "первый альбом остался в чате"


# ── прочие исходы черновика ──────────────────────────────────────────────────

async def test_pictures_without_a_text_say_so(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS, text="")
        await _pictures(s, dp, "a")
        assert draft_words.NO_TEXT in shown(s)[-1]


async def test_nobody_to_send_to_returns_to_the_marks_with_the_draft_alive(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await ready(s, dp, KS)
        fakes.people.reset("recipients").answer("recipients", [])
        await press(s, dp, SEND)
        assert answers(s)[-1] == (fail(notice.NOBODY), True) and "✅ Ксюша" in shown(s)[-1] and rich.HR not in shown(s)[-1]
        await press(s, dp, NEXT)
        assert answers(s)[-1] == (fail(notice.NOBODY), True) and (await fsm(s, dp).get_data())[memo.TEXT] == "Привет"
        fakes.people.reset("recipients").answer("recipients", [])
        await ready(s, dp, KS)
        assert rich.HR in shown(s)[-1] and notice.NOBODY in shown(s)[-1], "ввод — слоем: окна ему нет"
