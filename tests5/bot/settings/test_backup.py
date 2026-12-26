"""«💾 Бэкапы»: без ключевой фразы — одна кнопка «задать»; день и час — одна строка на два ключа и откат дня, когда
час не записан; «на e-mail» без ящика — вопрос; строки шлюзов — только с отклонением и без лишних чтений; ключевая
фраза — дважды, сообщение удаляется первым шагом, первая фраза нигде не лежит открыто.

Цена ошибки: фраза остаётся в истории чата или в данных диалога; опечатка во фразе — и копии не открыть; расписание
наполовину новое, а экран говорит об отказе; копии «на e-mail», которых некуда слать; чужое имя шлюза ломает разметку.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import replace

import pytest

from awgbot.agent.backups.model import CHANNEL, DAY, ENABLED, HOUR, SlotRow
from awgbot.agent.settings.model import UNWRITABLE
from awgbot.agent.slots.model import Channel, Slot
from awgbot.bot.callbacks import SetCB
from awgbot.proto.types import IfName, Moment
from awgbot.agent.backups.model import PHRASE_MIN
from awgbot.bot import errors
from awgbot.render import chat
from awgbot.render.settings import backup as words
from awgbot.render.settings import mailbox
from awgbot.render.settings import phrase as phrase_words
from tests5.bot.profiles import _card
from tests5.bot.settings._stand import COPIES, UID, stand
from tests5.kit.tg import ok

OPEN, PHRASE, WHEN = SetCB(sec="backup"), SetCB(sec="backup", act="do", key="phrase"), SetCB(sec="backup", act="edit",
                                                                                               key=DAY.key)
SECRET = "DUMMY-phrase-1234"
AT = Moment("2026-12-01T12:00:00+05:00")


def _slot(n: int, name: str, label: str = "") -> Slot:
    return Slot(id=n, device=100 + n, name=name, label=label,  # type: ignore[arg-type]
                link=IfName(f"awgs{n}"), lan_mode=False, lan_subnets=[], replacing=False, usable=True, created_at=AT)


def _channel(n: int, seen_at: Moment | None) -> Channel:
    return Channel(slot=n, online=False, link_fresh=None, since=None,  # type: ignore[arg-type]
                   seen_at=seen_at, ever=seen_at is not None, has_snap=False, snapshot_at=None, version="5.0.0", awg_generation=2, outdated=False, other=None,
                   clock_skew=None, egress_ok=None, lan_addr=None, srv_ep=None, fault=None)


def _state(h, **changes) -> None:
    h.modules["backups"].reset("state").answer("state", replace(COPIES, **changes))


async def _says(h, text: str | None, **extra) -> int:
    """Сообщение человека; ответ — его номер."""
    update = h.s.says(UID, text, extra=extra or None)
    await h.dp.feed_update(h.s.bot, update)
    return update.message.message_id


def _deleted(h) -> list[int]:
    return [m.message_id for m in h.s.tg.sent if m.__api_method__ == "deleteMessage"]


def _first_step(h) -> bool:
    """Показан первый шаг: приглашение называет предел длины."""
    return phrase_words.ask(PHRASE_MIN)[1] in h.shown


async def _data(h) -> dict:
    return await h.dp.fsm.get_context(bot=h.s.bot, chat_id=UID, user_id=UID).get_data()


# ── экран ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("slots", [False, True])
async def test_without_a_phrase_only_setting_it_is_offered(sockdir, slots):
    async with stand(sockdir) as h:
        _state(h, encryption=False, has_slots=slots, slots=[SlotRow(slot=1, state="waiting", keep_at=None)])
        await h.press(OPEN)
        datas = [d for d in _card.datas(h.shown) if d.startswith("set:backup:")]
        assert datas == [PHRASE.pack()] and 'style="primary"' in h.shown
        assert words.no_phrase(slots) in h.shown and words.no_phrase(not slots) not in h.shown
        assert h.modules["slots"].calls == [], "без фразы строк шлюзов нет — и слоты не читаются"


async def test_with_the_copies_off_day_and_channel_are_not_shown(sockdir):
    async with stand(sockdir, **{ENABLED.key: "false"}) as h:
        await h.press(OPEN)
        datas = _card.datas(h.shown)
        assert SetCB(sec="backup", act="toggle", key=ENABLED.key, val="on").pack() in datas
        assert WHEN.pack() not in datas and not [d for d in datas if ":pick:" in d]
        assert PHRASE.pack() in datas and SetCB(sec="backup", act="do", key="now").pack() in datas


@pytest.mark.parametrize("channel,word", [("telegram", "email"), ("email", "telegram")])
async def test_the_channel_word_writes_the_other_channel(sockdir, channel, word):
    async with stand(sockdir, **{DAY.key: "5", HOUR.key: "3"}) as h:
        _state(h, channel=channel)
        await h.press(OPEN)
        assert f">{words.when(5, 3)}</tg-button>" in h.shown
        pick = SetCB(sec="backup", act="pick", key=CHANNEL.key, val=word).pack()
        assert pick in _card.datas(h.shown)
        await h.press(pick)
        assert h.written == [(CHANNEL.key, word)] and h.answers[-1][0] == words.channel_said(word)


async def test_mail_without_a_mailbox_asks_to_connect_it_and_cancel_returns(sockdir):
    async with stand(sockdir) as h:
        h.settings.reset("set")
        h.settings.refuse("set", "failed", {"why": "no_mailbox"})
        await h.press(SetCB(sec="backup", act="pick", key=CHANNEL.key, val="email"))
        assert mailbox.FOR_COPIES in h.shown and "set:email:do:setup:backup" in _card.datas(h.shown)
        await h.press("x:set_backup:0")
        assert mailbox.FOR_COPIES not in h.shown and PHRASE.pack() in _card.datas(h.shown)


async def test_an_old_button_of_the_encryption_screen_is_stale(sockdir):
    async with stand(sockdir) as h:
        await h.press("set:backup:do:enc_set:")
        assert h.answers == [(chat.STALE_MENU, False)] and not await h.waiting()


async def test_a_refused_state_is_said_by_the_entry_and_nothing_breaks(sockdir):
    async with stand(sockdir) as h:
        h.modules["backups"].reset("state").refuse("state", "unavailable", {"via": "core", "code": "unavailable"})
        await h.press(OPEN)
        assert h.answers == [(errors.toast("host"), True)] and _card.bodies(h.s) == []


# ── шлюзы ────────────────────────────────────────────────────────────────────
async def test_gateway_rows_are_only_the_deviant_ones_and_only_offline_ones_read_their_channel(sockdir):
    async with stand(sockdir) as h:
        _state(h, has_slots=True, slots=[SlotRow(slot=1, state="offline", keep_at=AT),
                                          SlotRow(slot=2, state="outdated", keep_at=None),
                                          SlotRow(slot=3, state="waiting", keep_at=None)])
        listed = [_slot(1, "<b>NAS</b>", "да&ча"), _slot(2, "Pi4"), _slot(3, "Pi3"), _slot(4, "Pi5")]
        h.modules["slots"].reset("list").answer("list", listed)
        h.modules["slots"].answer("channel", _channel(1, Moment("2026-11-20T08:30:00+05:00")))
        await h.press(OPEN)
        assert [c["slot"] for c in h.modules["slots"].calls_of("channel")] == [1]
        assert "&lt;b&gt;NAS&lt;/b&gt;</tg-button> (да&amp;ча)" in h.shown and "<b>NAS</b>" not in h.shown
        assert [d for d in _card.datas(h.shown) if d.startswith("gws:")] == ["gws:card:1:", "gws:card:2:", "gws:card:3:"]
        assert "20.11" in h.shown and "01.12" in h.shown


async def test_without_deviant_gateways_the_slots_are_not_read(sockdir):
    async with stand(sockdir) as h:
        _state(h, has_slots=True)
        await h.press(OPEN)
        assert h.modules["slots"].calls == [] and "gws:" not in "".join(_card.datas(h.shown))


async def test_an_offline_gateway_that_never_was_seen_is_named_without_a_date(sockdir):
    async with stand(sockdir) as h:
        _state(h, has_slots=True, slots=[SlotRow(slot=1, state="offline", keep_at=None)])
        h.modules["slots"].reset("list").answer("list", [_slot(1, "NAS")]).answer("channel", _channel(1, None))
        await h.press(OPEN)
        assert f"{words.offline('', '')}</td>" in h.shown


# ── день и час ───────────────────────────────────────────────────────────────
async def test_day_and_hour_are_written_as_two_keys(sockdir):
    async with stand(sockdir) as h:
        await h.press(WHEN)
        await h.say(" 5   3 ")
        assert h.written == [(DAY.key, "5"), (HOUR.key, "3")] and f">{words.when(5, 3)}</tg-button></mark>" in h.shown
        assert not await h.waiting()


@pytest.mark.parametrize("said", ["31 12", "0 12", "5 24", "5", "5 3 1", "пять три", "５ 3", ""])
async def test_what_is_not_a_day_and_an_hour_is_asked_again(sockdir, said):
    async with stand(sockdir) as h:
        await h.press(WHEN)
        await h.say(said)
        assert "⚠️" in h.shown and "x:set_backup:0" in _card.datas(h.shown) and await h.waiting() and h.written == []


@pytest.mark.parametrize("refusal,back", [(("failed", {"why": UNWRITABLE, "file": "f", "line": 1}), True),
                                          (("timeout", {}), False)])
async def test_an_hour_not_written_brings_the_day_back(sockdir, refusal, back):
    """Исход неизвестен — час мог и записаться: вернуть день значило бы развести расписание самим."""
    async with stand(sockdir, **{DAY.key: "1"}) as h:
        await h.press(WHEN)
        h.settings.reset("set")
        h.settings.answer_with("set", lambda key, value: h.settings.get([key])[0])
        h.settings.refuse("set", *refusal)
        h.settings.answer_with("set", lambda key, value: h.settings.get([key])[0])
        await h.say("5 3")
        assert h.written == [(DAY.key, "5"), (HOUR.key, "3")] + ([(DAY.key, "1")] if back else [])


# ── ключевая фраза ───────────────────────────────────────────────────────────
async def test_the_phrase_is_asked_twice_deleted_at_once_and_never_kept_open(sockdir, caplog):
    caplog.set_level(logging.DEBUG)
    async with stand(sockdir) as h:
        h.s.tg.on("deleteMessage", ok(True))
        await h.press(PHRASE)
        assert "x:set_backup:0" in _card.datas(h.shown) and await h.waiting()
        first = await _says(h, f"  {SECRET} ")
        assert first in _deleted(h) and SECRET not in str(await _data(h)) and await h.waiting()
        second = await _says(h, SECRET)
        assert second in _deleted(h)
        assert [c["phrase"] for c in h.modules["backups"].calls_of("phrase_set")] == [SECRET]
        assert not await h.waiting() and f"<mark>{phrase_words.PHRASE_SET}" in h.shown and SECRET not in caplog.text


async def test_phrases_that_differ_start_anew(sockdir):
    async with stand(sockdir) as h:
        await h.press(PHRASE)
        await h.say(SECRET)
        await h.say(SECRET + "5")
        assert h.modules["backups"].calls_of("phrase_set") == [] and "⚠️" in h.shown and await h.waiting()
        await h.say("DUMMY-other-phrase")                   # снова первый шаг: принята, ждёт повтора
        await h.say("DUMMY-other-phrase")
        assert [c["phrase"] for c in h.modules["backups"].calls_of("phrase_set")] == ["DUMMY-other-phrase"]


@pytest.mark.parametrize("said", ["DUMMY12", "       DUMMY12  "])
async def test_a_short_phrase_is_deleted_and_asked_again(sockdir, said):
    async with stand(sockdir) as h:
        h.s.tg.on("deleteMessage", ok(True))
        await h.press(PHRASE)
        mid = await _says(h, said)
        assert mid in _deleted(h) and "⚠️" in h.shown and await h.waiting()
        assert h.modules["backups"].calls_of("phrase_set") == [] and _first_step(h)


@pytest.mark.parametrize("step", [1, 2])
async def test_not_a_text_is_deleted_and_asked_again_on_the_same_step(sockdir, step):
    photo = [{"file_id": "f", "file_unique_id": "u", "width": 1, "height": 1}]
    async with stand(sockdir) as h:
        h.s.tg.on("deleteMessage", ok(True))
        await h.press(PHRASE)
        if step == 2:
            await h.say(SECRET)
        mid = await _says(h, None, photo=photo)
        assert mid in _deleted(h) and "⚠️" in h.shown and await h.waiting()
        assert _first_step(h) is (step == 1)
        if step == 2:
            await h.say(SECRET)
            assert len(h.modules["backups"].calls_of("phrase_set")) == 1


async def test_a_short_refusal_of_the_agent_starts_anew_and_another_keeps_the_second_step(sockdir):
    async with stand(sockdir) as h:
        backups = h.modules["backups"]
        await h.press(PHRASE)
        await h.say(SECRET)
        backups.reset("phrase_set").refuse("phrase_set", "failed", {"why": "short"}).answer("phrase_set")
        await h.say(SECRET)
        assert _first_step(h) and await h.waiting()
        await h.say(SECRET)
        backups.reset("phrase_set").refuse("phrase_set", "timeout", {}).answer("phrase_set")
        await h.say(SECRET)
        assert await h.waiting(), "исход неизвестен — повтор второго шага остаётся"
        await h.say(SECRET)
        assert len(backups.calls_of("phrase_set")) == 3 and not await h.waiting()


async def test_two_messages_at_once_set_the_phrase_once(sockdir):
    gate = threading.Event()
    async with stand(sockdir) as h:
        h.s.tg.on("deleteMessage", ok(True))
        await h.press(PHRASE)
        await h.say(SECRET)
        backups = h.modules["backups"]
        backups.reset("phrase_set").answer_with("phrase_set", lambda phrase: gate.wait(10) and None)
        first = asyncio.create_task(_says(h, SECRET))
        await asyncio.sleep(0.3)
        second = asyncio.create_task(_says(h, SECRET))
        await asyncio.sleep(0.3)
        gate.set()
        mids = await asyncio.gather(first, second)
        assert len(backups.calls_of("phrase_set")) == 1 and set(mids) <= set(_deleted(h))
