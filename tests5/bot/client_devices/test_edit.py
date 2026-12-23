"""«✏️ Имя» и «✏️ Лимит трафика» своего устройства: ввод — под диалогом, правка — перезапись одним действием своего
устройства, карточка новым сообщением с итогом по прочитанному до действия; переспрос — без действия; отказ агента
оставляет ввод живым; устройство пропало — главная. Пресет — сразу; выше предела профиля — всплывашка с пределом из
отказа агента. Устройство от друга не правится: слова «устройства нет».

Цена ошибки: имя или предел чужого устройства; второе имя вторым сообщением; итог «было → стало» неверным «было»;
предел выше профиля без слов.
"""
from __future__ import annotations

import pytest

from awgbot.bot import dialog
from awgbot.bot.callbacks import DeviceCB, PresetCB
from awgbot.bot.handlers.client.devices import edit
from awgbot.bot.inputs import GB, TRAFFIC_GB_MAX
from awgbot.proto.errors import ApiError
from awgbot.render.devices import creation, limit as limit_words
from awgbot.render.devices import edit as words
from awgbot.render.textfmt.atoms import Toast, fail, toast_cap
from tests5.bot._entry import entry
from tests5.bot.client_devices._stand import (HELD, OWN, USER, answers, dispatcher, edits, fsm, press, say, section,
                                              sent)


def name(n: int = OWN) -> DeviceCB:
    return DeviceCB(action="edit_name", device_id=n)


def preset(val: int, n: int = OWN) -> PresetCB:
    return PresetCB(kind="devlimit", ref=n, val=val)


async def test_a_new_name_renames_once_and_the_card_comes_with_the_change(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, name())
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{edit.KIND_NAME}:{OWN}"
        s.tg.sent.clear()
        await say(s, dp, "  laptop  ")
        assert w.calls("devices", "rename") == [{"device": OWN, "name": "laptop"}]
        assert sent(s)[-1].startswith(words.renamed("dev1", "laptop") + "\n\n"), "карточка с итогом первой строкой"
        await say(s, dp, "again")
        assert len(w.calls("devices", "rename")) == 1, "второе сообщение после исполненного — мимо"


async def test_an_empty_name_asks_again_without_renaming(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, name())
        await say(s, dp, "   ")
        assert w.calls("devices", "rename") == [] and await fsm(s, dp).get_state() is not None, "ввод жив"


@pytest.mark.parametrize("refusal", ["busy", "timeout"])
async def test_a_refusal_keeps_the_input_and_a_retry_renames(refusal, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        real = w.rename
        w.fakes["devices"].reset("rename").raises("rename", ApiError(refusal, {}))
        w.fakes["devices"].answer_with("rename", lambda device, name: real(device, name))
        dp = dispatcher(s)
        await press(s, dp, name())
        await say(s, dp, "laptop")
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{edit.KIND_NAME}:{OWN}", "ввод жив"
        await say(s, dp, "laptop")
        assert len(w.calls("devices", "rename")) == 2 and w.devices[OWN].name == "laptop"


async def test_a_device_gone_while_typing_leads_to_the_main(mains, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, name())
        w.devices.pop(OWN)
        mains.clear()
        await say(s, dp, "laptop")
        assert len(mains) == 1 and await fsm(s, dp).get_state() is None


@pytest.mark.parametrize("data", [name(HELD), DeviceCB(action="edit_traffic", device_id=HELD), preset(-1, HELD)],
                         ids=["name", "traffic", "other"])
async def test_a_device_of_a_friend_is_not_edited(data, sockdir):
    async with entry(sockdir, USER) as s:
        await section(s)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, data)
        assert answers(s) == [(toast_cap(Toast.no_device), True)] and edits(s) == []
        assert await fsm(s, dp).get_state() is None


@pytest.mark.parametrize("cap, was", [(0, 0), (50 * GB, 0), (0, 50 * GB)], ids=["none", "capped", "own"])
async def test_a_preset_sets_the_limit_and_says_what_it_was(cap, was, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap, w.limits[OWN] = cap, was
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, preset(10))
        assert w.calls("traffic", "limit_device_put") == [{"device": OWN, "limit": 10 * GB}]
        assert edits(s)[0].startswith(limit_words.changed(was, 10 * GB, cap) + "\n\n")


async def test_a_preset_above_the_profile_says_the_limit_of_the_refusal(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap = 30 * GB
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, preset(50))
        assert answers(s) == [(fail(creation.over(30 * GB)), True)] and edits(s) == []
        assert OWN not in w.limits or w.limits[OWN] == 0


@pytest.mark.parametrize("said, why", [("many", limit_words.BAD_NUMBER), ("-3", limit_words.BAD_NUMBER),
                                       (str(TRAFFIC_GB_MAX + 1), limit_words.BAD_NUMBER)], ids=["word", "negative", "slip"])
async def test_a_wrong_number_asks_again_without_acting(said, why, sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap = 50 * GB
        dp = dispatcher(s)
        await press(s, dp, preset(-1))
        s.tg.sent.clear()
        await say(s, dp, said)
        assert sent(s) == [fail(why)] and w.calls("traffic", "limit_device_put") == []
        assert (await fsm(s, dp).get_data()).get(dialog.KEY) == f"{edit.KIND_LIMIT}:{OWN}"


async def test_a_number_is_judged_by_the_limit_of_now_and_not_of_the_opening(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap = 50 * GB
        dp = dispatcher(s)
        await press(s, dp, preset(-1))
        w.cap = 30 * GB
        s.tg.sent.clear()
        await say(s, dp, "40")
        assert sent(s) == [fail(creation.over(30 * GB))] and w.limits.get(OWN, 0) == 0
        w.cap = 0
        await say(s, dp, "100")
        assert w.limits[OWN] == 100 * GB, "предел сняли, пока человек вводил число"


async def test_a_number_sets_the_limit_once(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap = 50 * GB
        dp = dispatcher(s)
        await press(s, dp, preset(-1))
        s.tg.sent.clear()
        await say(s, dp, "15")
        await say(s, dp, "16")
        assert w.calls("traffic", "limit_device_put") == [{"device": OWN, "limit": 15 * GB}]
        assert sent(s)[-1].startswith(limit_words.changed(0, 15 * GB, 50 * GB) + "\n\n")


async def test_zero_returns_to_the_limit_of_the_profile(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap, w.limits[OWN] = 50 * GB, 10 * GB
        dp = dispatcher(s)
        await press(s, dp, preset(-1))
        s.tg.sent.clear()
        await say(s, dp, "0")
        assert w.limits[OWN] == 0
        assert sent(s)[-1].startswith(limit_words.changed(10 * GB, 0, 50 * GB) + "\n\n")
