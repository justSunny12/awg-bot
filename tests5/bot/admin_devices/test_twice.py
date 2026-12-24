"""Двойное касание и два сообщения подряд у каждого действия карточки устройства администратора — одновременно:
ровно один вызов действия у агента. Диалоговые действия (удаление, перенос, «➕ Слот и перенести», блокировка, снятие
выбранной причины, имя, своё число предела, заведение себе и профилю) берут диалог до первого ожидания; действия без
диалога (пресет предела, снятие одной причины с карточки, «➕ Слот и добавить») берут нажатое сообщение.
Подтверждение без открытого экрана (кнопка старого сообщения, в том числе прежней версии) — ни одного вызова, ответ
устаревшей кнопки.

Цена ошибки: два удаления, два переноса и два места двойным касанием; предел профиля, поднятый дважды; два
устройства вместо одного; кнопка недельной давности удаляет, переносит или блокирует без вопроса.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import AdminSelfCB, BlockCB, ClientCB, DelDeviceCB, DeviceCB, PresetCB, ReassignCB
from awgbot.render import chat
from tests5.bot.admin_devices._stand import admin_on, press, say, seats, spy, toasts, twice, twice_said
from tests5.bot.screens.kit import world_devices as WD
from tests5.bot.screens.kit import world_profiles as WP

KS, BR = WD.KS, WD.BR


def _d(action: str, n: int) -> DeviceCB:
    return DeviceCB(action=action, device_id=n)


def _bl(action: str, n: int, kind: str = "") -> BlockCB:
    return BlockCB(target="dev", action=action, ref=n, kind=kind)


PRESSES = {
    "delete": (WP.people, (DelDeviceCB(device_id=4, stage="ask"),), DelDeviceCB(device_id=4, stage="confirm"),
               "devices.remove"),
    "move": (WD.people_devices, (_d("reassign", 6),), ReassignCB(device_id=6, client_id=KS, stage="go"),
             "devices.move"),
    "move-slot": (WD.people_devices, (_d("reassign", 6), ReassignCB(device_id=6, client_id=BR, stage="go")),
                  ReassignCB(device_id=6, client_id=BR, stage="slot_yes"), "devices.move"),
    "preset": (WP.people, (_d("edit_traffic", 3),), PresetCB(kind="devlimit", ref=3, val=50), "traffic.limit_device_put"),
    "block": (WP.people, (_bl("menu_block", 3),), _bl("block", 3, "notified"), "blocks.device_block"),
    "unblock-one": (WD.dev_blocked, (_d("open", 3),), _bl("menu_unblock", 3), "blocks.device_unblock"),
    "unblock-chosen": (WD.dev_blocked_twice, (_d("open", 3), _bl("menu_unblock", 3)), _bl("unblock", 3, "all"),
                       "blocks.device_unblock"),
    "slot-add": (WP.people, (ClientCB(action="add_device", client_id=BR),),
                 ClientCB(action="add_device_slot", client_id=BR), "users.limit_put"),
}


@pytest.mark.parametrize("case", PRESSES, ids=list(PRESSES))
async def test_two_touches_at_once_act_once(case, tmp_path, monkeypatch, sockdir):
    world, ready, button, op = PRESSES[case]
    async with admin_on(tmp_path, monkeypatch, sockdir, world) as s:
        for step in ready:
            await press(s, step)
        seen = spy(monkeypatch)
        await twice(s, button)
        assert seen.count(op) == 1, seen


async def test_two_slot_touches_on_a_move_raise_the_limit_by_one(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir, WD.people_devices) as s:
        was = (await seats(s, BR)).limit
        await press(s, _d("reassign", 6))
        await press(s, ReassignCB(device_id=6, client_id=BR, stage="go"))
        await twice(s, ReassignCB(device_id=6, client_id=BR, stage="slot_yes"))
        assert (await seats(s, BR)).limit == was + 1


# подтверждение → (мир, шаги до него — карточка, но не экран вопроса, вызов агента)
CONFIRMS = {
    "delete": (WP.people, (_d("open", 4),), DelDeviceCB(device_id=4, stage="confirm"), "devices.remove"),
    "move": (WD.people_devices, (_d("open", 6),), ReassignCB(device_id=6, client_id=KS, stage="go"), "devices.move"),
    "move-slot": (WD.people_devices, (_d("open", 6),), ReassignCB(device_id=6, client_id=BR, stage="slot_yes"),
                  "devices.move"),
    "block": (WP.people, (_d("open", 3),), _bl("block", 3, "notified"), "blocks.device_block"),
    "block-420": (WP.people, (_d("open", 3),), "bl:dev:block:3:notified:-1", "blocks.device_block"),
    "block-cancelled": (WP.people, (_bl("menu_block", 3), _bl("cancel", 3)), _bl("block", 3, "notified"),
                        "blocks.device_block"),
    "unblock-chosen": (WD.dev_blocked_twice, (_d("open", 3),), _bl("unblock", 3, "all"), "blocks.device_unblock"),
    "unblock-420": (WD.dev_blocked_twice, (_d("open", 3),), "bl:dev:unblock:3:all:-1", "blocks.device_unblock"),
}


@pytest.mark.parametrize("case", CONFIRMS, ids=list(CONFIRMS))
async def test_a_confirmation_without_its_open_screen_does_nothing(case, tmp_path, monkeypatch, sockdir):
    world, ready, button, op = CONFIRMS[case]
    async with admin_on(tmp_path, monkeypatch, sockdir, world) as s:
        for step in ready:
            await press(s, step)
        seen = spy(monkeypatch)
        await press(s, button)
        assert seen.count(op) == 0, seen
        assert toasts(s)[-1] == chat.STALE_MENU


SAYS = {
    "rename": ((_d("edit_name", 3),), "Телефон Ксюши", "devices.rename"),
    "limit-number": ((_d("edit_traffic", 3), PresetCB(kind="devlimit", ref=3, val=-1)), "30",
                     "traffic.limit_device_put"),
    "add-self": ((AdminSelfCB(action="add"),), "iPad", "devices.add"),
    "add-profile": ((ClientCB(action="add_device", client_id=KS),), "Планшет", "devices.add"),
}


@pytest.mark.parametrize("case", SAYS, ids=list(SAYS))
async def test_two_messages_at_once_act_once(case, tmp_path, monkeypatch, sockdir):
    ready, said, op = SAYS[case]
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        for step in ready:
            await press(s, step)
        seen = spy(monkeypatch)
        await twice_said(s, said)
        assert seen.count(op) == 1, seen
        await say(s, said)
        assert seen.count(op) == 1, "диалог закрыт исполненным действием"
