"""Сбои посреди рассылки объявления и черновик, который Telegram не принял.

Пауза Telegram и обрыв сети у одного адресата не мешают прочим, ему — один повтор в конце; не помогло — в отчёте он
недоставленный. Неизвестный исход начисления закрывает черновик, отказ чтения — нет: ничего не исполнено. Разметка,
которую Telegram отверг, — ответом на черновик. Картинки: превью одно на пачку, прежнее уходит, разосланный альбом
остаётся следом. Длиннее предела — отказ и на превью, и на кнопке, пережившей превью.

Цена ошибки: из-за одного чата объявление не доходит остальным; отчёт называет заблокировавшим того, у кого моргнула
сеть; черновик пропадает от отказа чтения; дни начислены второй раз; каждому адресату уходит то, что Telegram отвергнет.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from awgbot.agent.subscription.model import DaysAdded
from awgbot.bot import dialog, errors, links
from awgbot.bot.callbacks import HideKeepCB
from awgbot.bot.handlers.admin.broadcast import common
from awgbot.bot.tg import pace as tg_pace
from awgbot.render.broadcast import announcement as notice
from awgbot.render.broadcast import draft as draft_words
from awgbot.render.broadcast import send as send_words
from tests5.bot._entry import entry
from tests5.bot.broadcast._stand import (FOREVER, KS, UID, WHO, answers, calls, chat_of, delivering, dispatcher, fsm, plan,
                                         press, say, section, to)
from tests5.bot.broadcast.test_flow import SEND, _ready
from tests5.kit.tg import bad, net, retry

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
    monkeypatch.setattr(common, "SETTLE_S", 0)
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
    return next(m.text for m in calls(s, "sendMessage") if int(m.chat_id) == UID and "✅" in (m.text or ""))


@pytest.mark.parametrize("trouble", [retry(int(tg_pace.NET_HIGH_S)), net(connect=True)], ids=["429", "network"])
@pytest.mark.parametrize(("times", "delivered"), [(1, 2), (9, 1)], ids=["passes", "stays"])
async def test_a_trouble_of_one_chat_is_repeated_once_after_the_others(sockdir, slept, trouble, times, delivered):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, FOREVER)
        s.tg.reset("sendMessage").on("sendMessage", _failing(HERS, trouble, times))
        s.tg.sent.clear()
        await press(s, dp, SEND)
        order = [int(m.chat_id) for m in calls(s, "sendMessage") if int(m.chat_id) != UID]
        assert order.count(HERS) == 2 and order.count(FOREVERS) == 1 and order[-1] == HERS
        assert slept and max(slept) >= tg_pace.NET_LOW_S, "повтор — после паузы"
        named = [] if delivered == 2 else [(KS, "Ксюша")]
        # адресатов трое: держатель устройства Ксюши — третий
        want = send_words.report([(KS, "Ксюша"), (FOREVER, "Вечный")], True, delivered + 1, named, 0, "alpha_bot")
        assert _report(s) == links.mark_new(want)


async def test_a_failed_read_before_the_extension_keeps_the_draft(sockdir):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, ext=True)
        fakes.users.reset("list").refuse("list", "timeout")
        await press(s, dp, SEND)
        assert fakes.sub.calls_of("days_add") == [] and to(s, HERS) == []
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{common.KIND}:0", "ничего не исполнено — повтор возможен"


@pytest.mark.parametrize(("name", "data"), [("unavailable", {"why": "closed"}), ("failed", {"why": "interrupted"})])
async def test_an_unknown_outcome_of_the_extension_never_repeats_it(sockdir, monkeypatch, name, data):
    async with entry(sockdir, WHO) as s:
        fakes = await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, ext=True)
        fakes.sub.reset("days_add").refuse("days_add", name, data)
        if name == "unavailable":
            # закрытое соединение собирает сам бот: отказ агента с тем же именем нёс бы звено
            monkeypatch.setattr(errors, "kind_of", lambda e: "agent")
        await press(s, dp, SEND)
        fakes.sub.reset("days_add").answer_with("days_add", lambda profiles, days: DaysAdded(plan=[plan(p, days) for p in profiles]))
        await press(s, dp, SEND)
        assert len(fakes.sub.calls_of("days_add")) == 1 and to(s, HERS) == []


async def test_a_markup_telegram_refused_is_answered_to_the_draft_and_the_next_preview_replaces_it(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS)
        s.tg.reset("sendMessage").on("sendMessage", bad("Bad Request: can't parse entities"), delivering())
        s.tg.sent.clear()
        await say(s, dp, "ещё")
        said = calls(s, "sendMessage")[-1]
        assert said.text == draft_words.refused(False) and said.reply_parameters.message_id == s._mid
        shown = (await fsm(s, dp).get_data())[common.SHOWN]
        s.tg.sent.clear()
        await say(s, dp, "снова")
        gone = [i for m in calls(s, "deleteMessages") for i in m.message_ids]
        assert shown and gone == shown


# ── картинки ─────────────────────────────────────────────────────────────────

def _photo(file_id: str, caption: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"photo": [{"file_id": file_id, "file_unique_id": file_id, "width": 1, "height": 1}]}
    return {**out, "caption": caption} if caption else out


async def _pictures(s: Any, dp: Any, *files: str, caption: str | None = None) -> None:
    for i, f in enumerate(files):
        await say(s, dp, None, _photo(f, caption if i == 0 else None))
    task = common.pending(UID)
    assert task is not None
    await task


async def test_an_album_gives_one_preview_and_goes_to_people_as_an_album(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS)
        s.tg.sent.clear()
        await _pictures(s, dp, "a", "b", caption="подпись")
        (album,) = calls(s, "sendMediaGroup")
        assert [m.media for m in album.media] == ["a", "b"] and album.media[0].caption == "подпись"
        shown = (await fsm(s, dp).get_data())[common.ALBUM]
        s.tg.sent.clear()
        await press(s, dp, SEND)
        assert [[m.media for m in one.media] for one in to(s, HERS)] == [["a", "b"]]
        gone = [i for m in calls(s, "deleteMessages") for i in m.message_ids]
        assert shown and not set(shown) & set(gone), "разосланный альбом — след, а не служебное"


async def test_pictures_that_come_all_at_once_give_one_preview_with_all_of_them(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS)
        s.tg.sent.clear()
        await asyncio.gather(*(say(s, dp, None, _photo(f)) for f in ("a", "b", "c")))
        before = {t for t in asyncio.all_tasks() if t.get_name().startswith("bc-preview")}
        await asyncio.gather(*before, return_exceptions=True)
        (album,) = calls(s, "sendMediaGroup")
        assert sorted(m.media for m in album.media) == ["a", "b", "c"]


async def test_the_next_piece_takes_the_previous_album_and_block_away_but_not_the_pieces(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS)
        await _pictures(s, dp, "a", "b")
        shown = (await fsm(s, dp).get_data())[common.SHOWN]
        s.tg.sent.clear()
        await say(s, dp, "текст")
        gone = [i for m in calls(s, "deleteMessages") for i in m.message_ids]
        assert len(shown) == 3 and gone == shown


async def test_pictures_over_the_album_are_said_and_not_taken(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS)
        await _pictures(s, dp, *(f"f{i}" for i in range(12)))
        assert len(calls(s, "sendMediaGroup")[-1].media) == 10
        assert calls(s, "sendMessage")[-1].text.startswith(draft_words.too_many(10))


# ── пределы ──────────────────────────────────────────────────────────────────

async def test_a_picture_after_a_long_text_changes_the_limit_of_the_draft_and_of_the_button(sockdir):
    text = "ж" * (notice.limit(True, False) + 1)
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, text=text)
        s.tg.sent.clear()
        await _pictures(s, dp, "a")
        long = draft_words.too_long(len(text), notice.limit(True, False), True)
        assert [m.text for m in calls(s, "sendMessage")] == [long] and calls(s, "sendPhoto") == []
        await press(s, dp, SEND)
        assert answers(s)[-1] == (send_words.too_long(len(text), notice.limit(True, False)), True)
        assert to(s, HERS) == [] and (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{common.KIND}:0"


async def test_the_length_is_counted_as_telegram_counts_it(sockdir):
    text = "🙂" * (notice.limit(False, False) // 2 + 1)
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS, text=text)
        assert calls(s, "sendMessage")[-1].text == draft_words.too_long(2 * len(text), notice.limit(False, False), False)


async def test_people_keep_the_announcement_when_its_button_expires(sockdir):
    async with entry(sockdir, WHO) as s:
        await section(s)
        dp = dispatcher(s)
        await _ready(s, dp, KS)
        await press(s, dp, SEND)
        (hers,) = to(s, HERS)
        assert [b.callback_data for row in hers.reply_markup.inline_keyboard for b in row] == [HideKeepCB().pack()]

