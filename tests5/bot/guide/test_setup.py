"""Подключение в гайде: выбор устройства (пользователю — свои, гостю — переданные), шаг способа, выдача без выхода и
«📶 Подключаемся»; скрытые причины на выборе не видны.

Цена ошибки: пользователь настраивает в гайде чужое переданное устройство; двойное касание выдаёт ключ дважды;
старая кнопка пропавшего устройства роняет шаг; значок выбора выдаёт тихую блокировку администратора.
"""
from __future__ import annotations

import asyncio
import dataclasses

import pytest

from awgbot.agent.blocks.model import DeviceClosure
from awgbot.agent.configs.model import Config
from awgbot.bot.callbacks import DeviceCB, GuideCB, Menu
from awgbot.render import issue
from awgbot.render.guide import connected, setup
from awgbot.render.textfmt.atoms import Toast, toast_cap
from tests5.bot._entry import entry
from tests5.bot.devices._gen import CONF, HOLDER, MID, VPN, device, lent, message, person
from tests5.bot.guide._stand import MAIN, answers, buttons, calls, press, section
from tests5.kit.tg import ok

LIST = GuideCB(guide="connect", step=0)


def _pick(n: int) -> str:
    return DeviceCB(action="gen_guide", device_id=n).pack()


async def test_the_user_picks_from_his_own_devices_only(sockdir):
    async with entry(sockdir, person(lent(5))) as s:
        dp, f = await section(s, own=[device(1)], held=[lent(5)])
        await press(s, dp, LIST)
        (shown,) = calls(s, "editMessageText")
        assert _pick(1) in buttons(shown.reply_markup) and _pick(5) not in buttons(shown.reply_markup)
        assert f.devices.calls_of("held") == [], "переданные пользователю в гайде не читаются"


async def test_the_guest_picks_from_the_held_devices_and_cannot_add(sockdir):
    async with entry(sockdir, person(lent(5), lent(6), own=False)) as s:
        dp, f = await section(s, held=[lent(5), lent(6)])
        await press(s, dp, LIST)
        (shown,) = calls(s, "editMessageText")
        got = buttons(shown.reply_markup)
        assert _pick(5) in got and _pick(6) in got
        assert GuideCB(guide="connect", step=-1).pack() not in got and f.devices.calls_of("seats") == []


@pytest.mark.parametrize("reason", ["admin_silent", "paused"])
async def test_hidden_reasons_give_the_same_pick_as_none(sockdir, reason):
    """Тихая блокировка и пауза администратора — среди причин, но не среди видимых владельцу: выбор тот же."""
    shown = []
    for closures in ([], [DeviceClosure(device=1, reasons=[reason], shown=[])]):
        async with entry(sockdir, person()) as s:
            dp, _ = await section(s, own=[device(1)], closures=closures)
            await press(s, dp, LIST)
            (got,) = calls(s, "editMessageText")
            shown.append((got.rich_message.html, buttons(got.reply_markup), [b.text for r in got.reply_markup.inline_keyboard
                                                                 for b in r]))
    assert shown[0] == shown[1]


async def test_a_picked_device_drops_the_list_and_sends_its_setup(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, own=[device(1, "Phone")])
        await press(s, dp, _pick(1))
        assert MID in [m.message_id for m in calls(s, "deleteMessage")]
        assert [m.text for m in calls(s, "sendMessage")] == [setup.text("Phone")]


@pytest.mark.parametrize("data", [_pick(4), GuideCB(guide="connect", step=1, dev=4).pack()], ids=["pick", "back"])
async def test_a_vanished_or_foreign_device_is_not_found_and_the_step_stays(sockdir, data):
    async with entry(sockdir, person(lent(4))) as s:
        dp, _ = await section(s, own=[device(1)], held=[lent(4)])
        await press(s, dp, data)
        assert answers(s) == [(toast_cap(Toast.no_device), True)]
        assert calls(s, "deleteMessage") == [] and calls(s, "sendMessage") == []


async def test_the_issue_of_a_vanished_device_is_not_found(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        await press(s, dp, GuideCB(guide="connect", step=1, dev=7, kind="link"))
        assert answers(s) == [(toast_cap(Toast.no_device), True)] and calls(s, "sendMessage") == []


@pytest.mark.parametrize("variant", ["connect", "connect_apple"])
async def test_the_issue_sends_bare_content_then_the_connect_step_as_the_menu(sockdir, variant):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        await press(s, dp, GuideCB(guide=variant, step=1, dev=1, kind="link"))
        sent = calls(s, "sendMessage")
        assert [m.reply_markup is None for m in sent] == [True, False], "ключ — без выхода, шаг — с кнопками"
        assert sent[-1].text == connected.TEXT
        toggle = GuideCB(guide="toggle", step=0).pack() in buttons(sent[-1].reply_markup)
        assert toggle == (variant == "connect_apple")


async def test_a_double_press_of_the_issue_gives_the_key_once(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        data = GuideCB(guide="connect", step=1, dev=1, kind="link")
        await asyncio.gather(press(s, dp, data), press(s, dp, data))
        assert len(f.configs.calls_of("of_device")) == 1
        assert [m.text for m in calls(s, "sendMessage")].count(connected.TEXT) == 1


@pytest.mark.parametrize("refusal", [("timeout", {}), ("failed", {"why": "no_key"}), ("failed", {"why": "gateway"}),
                                     ("unavailable", {"via": "core"})], ids=["timeout", "no_key", "gateway", "host"])
async def test_a_refused_config_leaves_the_step_and_the_repeat_gives_the_key(sockdir, refusal):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1)])
        real = Config(device=1, conf=CONF, vpn=VPN)
        f.configs.reset("of_device").refuse("of_device", *refusal).answer("of_device", real)
        data = GuideCB(guide="connect", step=1, dev=1, kind="link")
        await press(s, dp, data)
        assert calls(s, "deleteMessage") == [] and calls(s, "sendMessage") == [] and answers(s)[-1][1] is True
        await press(s, dp, data)
        assert [m.text for m in calls(s, "sendMessage")].count(connected.TEXT) == 1


async def test_a_device_without_a_key_is_an_alert_and_the_step_stays(sockdir):
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[device(1, keyed=False)])
        await press(s, dp, GuideCB(guide="connect", step=1, dev=1, kind="link"))
        assert answers(s) == [(toast_cap(issue.NO_KEY), True)] and calls(s, "editMessageText") == []
        assert calls(s, "sendMessage") == [] and f.configs.calls_of("of_device") == []


async def test_the_guide_of_a_user_gives_no_key_of_a_lent_device(sockdir):
    async with entry(sockdir, person(lent(4))) as s:
        dp, f = await section(s, own=[device(1)], held=[lent(4)])
        await press(s, dp, GuideCB(guide="connect", step=1, dev=4, kind="link"))
        assert answers(s) == [(toast_cap(Toast.no_device), True)] and f.configs.calls_of("of_device") == []


async def test_all_the_keys_of_the_guide_leave_with_the_exit_to_the_menu(sockdir):
    async with entry(sockdir, person()) as s:
        dp, _ = await section(s, own=[device(1)])
        s.tg.reset("sendMessage").on("sendMessage", *(ok(message(n)) for n in (701, 702, 703, 704)))
        for mid in (MID, 702):                               # выдача, «⬅️ Назад» на месте шага и ещё одна
            await press(s, dp, GuideCB(guide="connect", step=1, dev=1, kind="link"), mid=mid)
        s.tg.sent.clear()
        await press(s, dp, Menu(action="main"), mid=704)
        gone = [i for m in calls(s, "deleteMessages") for i in m.message_ids]
        assert gone == [701, 703] and [m.text for m in calls(s, "editMessageText")] == [MAIN]


async def test_the_guide_gives_the_owner_no_key_of_what_he_gave_to_a_friend(sockdir):
    given = dataclasses.replace(device(1), holder=HOLDER)
    async with entry(sockdir, person()) as s:
        dp, f = await section(s, own=[given])
        await press(s, dp, GuideCB(guide="connect", step=1, dev=1, kind="link"))
        assert answers(s) == [(toast_cap(Toast.no_device), True)] and f.configs.calls_of("of_device") == []
