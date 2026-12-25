"""Двойное касание и два сообщения подряд у каждого действия карточки устройства администратора — одновременно:
ровно один вызов действия у агента. Диалоговые действия (удаление, перенос, «➕ Слот и перенести», блокировка, снятие
выбранной причины, имя, своё число предела, заведение себе и профилю) берут диалог до первого ожидания; действия без
диалога (пресет предела, снятие одной причины с карточки) берут нажатое сообщение. «➕ Слот и добавить» только
открывает ввод имени слоем над карточкой: место добавляет само заведение (`devices.add` с `add_slot`) — одно на два
сообщения, отдельной записи предела нет; отменённый ввод предел не меняет.
Подтверждение без открытого экрана (кнопка старого сообщения, в том числе прежней версии) — ни одного вызова, ответ
устаревшей кнопки.

Цена ошибки: два удаления, два переноса и два места двойным касанием; предел профиля, поднятый дважды; два
устройства вместо одного; кнопка недельной давности удаляет, переносит или блокирует без вопроса.
"""
from __future__ import annotations

import pytest

from typing import Any

from awgbot.bot import agent
from awgbot.bot.callbacks import AdminSelfCB, BlockCB, CancelCB, ClientCB, DelDeviceCB, DeviceCB, PresetCB, ReassignCB
from awgbot.bot.handlers.admin.devices import common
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


def _calls(monkeypatch: Any) -> list[tuple[str, Any]]:
    """Вызовы бота к агенту по порядку — с параметрами."""
    seen: list[tuple[str, Any]] = []
    real = agent._Wire.call

    def call(self: Any, method: str, params: Any = None, **kw: Any) -> Any:
        seen.append((method, params))
        return real(self, method, params, **kw)
    monkeypatch.setattr(agent._Wire, "call", call)
    return seen


SLOT = (ClientCB(action="add_device", client_id=BR), ClientCB(action="add_device_slot", client_id=BR))


async def test_a_slot_with_the_new_device_is_one_add_with_the_slot_and_raises_the_limit_once(tmp_path, monkeypatch,
                                                                                            sockdir):
    """У Бори мест нет: «➕ Слот и добавить», затем имя двумя сообщениями сразу — одно заведение со слотом, предел +1, без
    отдельной записи предела."""
    async with admin_on(tmp_path, monkeypatch, sockdir, WP.people) as s:
        was = await seats(s, BR)
        assert not was.free, "у Бори должно не быть мест"
        await press(s, SLOT[0])
        seen = _calls(monkeypatch)
        await twice(s, SLOT[1])
        assert not [m for m, _ in seen if m in ("devices.add", "users.limit_put")], "нажатие «Слот и добавить» уже действует"
        await twice_said(s, "Планшет-2")
        adds = [p for m, p in seen if m == "devices.add"]
        assert len(adds) == 1 and adds[0]["add_slot"] is True, adds
        assert "users.limit_put" not in [m for m, _ in seen]
        assert (await seats(s, BR)).limit == was.limit + 1


async def test_a_cancelled_slot_input_keeps_the_limit(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir, WP.people) as s:
        was = (await seats(s, BR)).limit
        for step in SLOT:
            await press(s, step)
        seen = _calls(monkeypatch)
        await press(s, CancelCB(kind=common.PROFILE, ref=BR))
        await say(s, "Планшет-2")                    # ввод закрыт: имя уже не заводит
        assert not [m for m, _ in seen if m in ("devices.add", "users.limit_put")]
        assert (await seats(s, BR)).limit == was


# подтверждение → (мир, шаги до него — карточка, но не экран вопроса, вызов агента)
CONFIRMS = {
    "delete": (WP.people, (_d("open", 4),), DelDeviceCB(device_id=4, stage="confirm"), "devices.remove"),
    "move": (WD.people_devices, (_d("open", 6),), ReassignCB(device_id=6, client_id=KS, stage="go"), "devices.move"),
    "move-slot": (WD.people_devices, (_d("open", 6),), ReassignCB(device_id=6, client_id=BR, stage="slot_yes"),
                  "devices.move"),
    "block": (WP.people, (_d("open", 3),), _bl("block", 3, "notified"), "blocks.device_block"),
    "block-420": (WP.people, (_d("open", 3),), "bl:dev:block:3:notified:-1", "blocks.device_block"),
    "block-cancelled": (WP.people, (_bl("menu_block", 3), CancelCB(kind="dev", ref=3)), _bl("block", 3, "notified"),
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
