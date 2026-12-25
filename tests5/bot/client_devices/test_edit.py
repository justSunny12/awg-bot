"""«✏️ Имя» и «лимит» своего устройства: ввод — слоем под диалогом, правка — перезапись одним действием своего
устройства, итог — новым значением на карточке; негодный ввод — тот же слой с причиной, без действия; отказ агента
оставляет ввод живым; устройство пропало — причина на списке. Пресет — сразу; итог по прочитанному до действия; выше
предела профиля — всплывашка с пределом из отказа агента. Устройство от друга не правится: слова «устройства нет».

Цена ошибки: имя или предел чужого устройства; второе имя вторым сообщением; итог «было → стало» неверным «было»;
предел выше профиля без слов.
"""
from __future__ import annotations

import pytest

from awgbot.bot import dialog
from awgbot.bot.callbacks import CancelCB, DeviceCB, PresetCB
from awgbot.bot.handlers.client.devices import edit
from awgbot.bot.inputs import GB, TRAFFIC_GB_MAX
from awgbot.proto.errors import ApiError
from awgbot.render import chat as chat_words
from awgbot.render.devices import card, creation, limit as limit_words
from awgbot.render.devices import edit as words
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import Toast, fail, toast_cap
from tests5.bot._entry import entry
from tests5.bot.client_devices._stand import (HELD, OWN, USER, answers, dispatcher, edits, fsm, press, say, section)


def name(n: int = OWN) -> DeviceCB:
    return DeviceCB(action="edit_name", device_id=n)


def _layer(s) -> str:
    """Слой последней правки — под чертой."""
    return edits(s)[-1].partition(rich.HR)[2]


def _refused(why: str, prompt: tuple[str, ...]) -> str:
    """Отказ над той же подсказкой: ввод жив."""
    cancel = rich.button(chat_words.CANCEL, CancelCB(kind="dev", ref=OWN).pack())
    return "".join([rich.para(fail(why)), *prompt, rich.row(cancel)])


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
        assert "laptop" in edits(s)[-1] and rich.HR not in edits(s)[-1], "карточка с новым именем, слоя нет"
        await say(s, dp, "again")
        assert len(w.calls("devices", "rename")) == 1, "второе сообщение после исполненного — мимо"


async def test_an_empty_name_asks_again_without_renaming(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, name())
        await say(s, dp, "   ")
        assert w.calls("devices", "rename") == [] and await fsm(s, dp).get_state() is not None, "ввод жив"
        assert _layer(s) == _refused(chat_words.NAME_EMPTY, words.rename("dev1"))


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


async def test_a_device_gone_while_typing_is_told_over_the_list(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, name())
        w.devices.pop(OWN)
        await say(s, dp, "laptop")
        assert _layer(s).startswith(rich.para(fail(Toast.no_device))) and "dev2" in edits(s)[-1] and await fsm(s, dp).get_state() is None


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
        assert answers(s) == [(limit_words.changed_toast(was, 10 * GB, cap), False)] and rich.HR not in edits(s)[0]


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
        assert _layer(s) == _refused(why, limit_words.number(50 * GB)) and w.calls("traffic", "limit_device_put") == []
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
        assert _layer(s) == _refused(creation.over(30 * GB), limit_words.number(30 * GB)) and w.limits.get(OWN, 0) == 0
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
        assert rich.HR not in edits(s)[-1] and edits(s)[-1].count("<mark>") == 1, "новый предел подсвечен"


async def test_zero_returns_to_the_limit_of_the_profile(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.cap, w.limits[OWN] = 50 * GB, 10 * GB
        dp = dispatcher(s)
        await press(s, dp, preset(-1))
        s.tg.sent.clear()
        await say(s, dp, "0")
        assert w.limits[OWN] == 0
        assert edits(s)[-1].count("<mark>") == 1


@pytest.mark.parametrize("on", [True, False])
async def test_the_access_by_the_gateways_is_put_to_the_value_of_the_button(on, sockdir):
    """Второе касание того же слова повторяет желаемое, а не возвращает как было."""
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.rf_allowed, w.rf[OWN] = True, not on
        dp = dispatcher(s)
        s.tg.sent.clear()
        want = DeviceCB(action="rf_on" if on else "rf_off", device_id=OWN)
        await press(s, dp, want)
        await press(s, dp, want)
        assert w.rf[OWN] is on and answers(s) == [(card.rf_said(on), False)] * 2
        back = DeviceCB(action="rf_off" if on else "rf_on", device_id=OWN)
        assert back.pack() in edits(s)[-1] and want.pack() not in edits(s)[-1]


async def test_the_access_of_a_device_that_is_gone_is_not_said_to_be_on(sockdir):
    async with entry(sockdir, USER) as s:
        w = await section(s)
        w.rf_allowed = True
        w.devices.pop(OWN)
        dp = dispatcher(s)
        s.tg.sent.clear()
        await press(s, dp, DeviceCB(action="rf_on", device_id=OWN))
        assert answers(s) == [(toast_cap(Toast.no_device), True)] and edits(s) == []


@pytest.mark.parametrize("data", [name(), DeviceCB(action="edit_traffic", device_id=OWN), preset(-1)],
                         ids=["name", "limit", "number"])
async def test_a_layer_and_the_card_under_it_are_one_batch_of_reads(data, sockdir):
    async with entry(sockdir, USER) as s:
        await section(s)
        dp = dispatcher(s)
        s.agent.actors.clear()
        await press(s, dp, data)
        reads = [op for op, _ in s.agent.actors if op.rpartition(".")[2] in ("get", "parties", "of_device")]
        assert len(reads) == len(set(reads)) == 3, reads
