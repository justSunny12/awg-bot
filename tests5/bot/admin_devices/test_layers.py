"""Слои над карточкой устройства администратора — над собранной ролью сервера: «Отмена» вопроса про слот возвращает к выбору
профиля, и перенос из него по-прежнему возможен, а предел не вырос; «Отмена» прочих слоёв — карточка, и действие закрытого
слоя уже не исполняется; у своего устройства блокировка — без тумблера и не тихая; сняли одну из трёх ручных причин —
сказано, что остались другие, и устройство закрыто; после удаления своего — «Мои устройства».

Цена ошибки: «Отмена» прибавляет место или закрывает начатый перенос; отменённое удаление исполняется следующим касанием;
администратору сказано «разблокировано» об устройстве, которое ещё закрыто.
"""
from __future__ import annotations

import pytest

from awgbot.agent.blocks import api as blocks_api
from awgbot.bot.callbacks import BlockCB, CancelCB, DelDeviceCB, DeviceCB, PresetCB, ReassignCB
from awgbot.render import chat
from awgbot.render.devices import block as block_words
from awgbot.render.devices import mine as mine_words
from awgbot.render.textfmt import rich
from tests5.bot.admin_devices._stand import ADMIN, admin_on, bodies, device, press, seats, spy, toasts
from tests5.bot.profiles._card import datas
from tests5.bot.screens.kit import world_devices as WD

KS, BR, ALIEN, PHONE, MINE = WD.KS, WD.BR, 6, 3, 2
CARD = CancelCB(kind="dev", ref=PHONE)


def _bl(action: str, n: int, kind: str = "") -> BlockCB:
    return BlockCB(target="dev", action=action, ref=n, kind=kind)


async def test_a_refused_slot_goes_back_to_the_choice_and_the_move_is_still_open(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir, WD.people_devices) as s:
        was = (await seats(s, BR)).limit
        await press(s, DeviceCB(action="reassign", device_id=ALIEN))
        choice = bodies(s)[-1]
        await press(s, ReassignCB(device_id=ALIEN, client_id=BR, stage="go"))
        host, line, layer = bodies(s)[-1].partition(rich.HR)
        assert line and host == choice
        await press(s, datas(layer)[-1])
        assert bodies(s)[-1] == choice and (await seats(s, BR)).limit == was
        await press(s, ReassignCB(device_id=ALIEN, client_id=KS, stage="go"))
        assert (await device(s, ALIEN)).profile == KS


CLOSED = {
    "delete": (DelDeviceCB(device_id=PHONE, stage="ask"), DelDeviceCB(device_id=PHONE, stage="confirm"), "devices.remove"),
    "block": (_bl("menu_block", PHONE), _bl("block", PHONE, "notified"), "blocks.device_block"),
    "limit": (DeviceCB(action="edit_traffic", device_id=PHONE), PresetCB(kind="devlimit", ref=PHONE, val=50),
              "traffic.limit_device_put"),
}


@pytest.mark.parametrize("case", CLOSED)
async def test_a_cancelled_layer_leaves_the_card_and_its_button_does_nothing(case, tmp_path, monkeypatch, sockdir):
    ask, act, op = CLOSED[case]
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, DeviceCB(action="open", device_id=PHONE))
        card = bodies(s)[-1]
        await press(s, ask)
        assert bodies(s)[-1].startswith(card + rich.HR) and CARD.pack() in datas(bodies(s)[-1])
        await press(s, CARD)
        assert bodies(s)[-1] == card
        seen = spy(monkeypatch)
        await press(s, act)
        assert op not in seen and toasts(s)[-1] == chat.STALE_MENU


async def test_a_device_of_the_admin_is_blocked_without_the_toggle(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, _bl("menu_block", MINE, "silent"))          # тумблер прежнего экрана: уведомлять всё равно некого
        assert datas(bodies(s)[-1].partition(rich.HR)[2]) == [_bl("block", MINE, "notified").pack(),
                                                              CancelCB(kind="dev", ref=MINE).pack()]
        await press(s, _bl("block", MINE, "notified"))
        closure = await s.world.wire(ADMIN, blocks_api.Api, "blocks", "device", MINE)
        assert list(closure.reasons) == ["admin_notified"] and toasts(s)[-1] == block_words.blocked(silent=False)


async def test_one_of_three_blocks_lifted_says_that_others_stay(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir, WD.dev_blocked_twice) as s:
        await s.world.wire(ADMIN, blocks_api.Api, "blocks", "device_block", PHONE, "admin_silent")
        await press(s, _bl("menu_unblock", PHONE))
        await press(s, _bl("unblock", PHONE, "user"))
        assert toasts(s)[-1] == block_words.lifted("user", 2) != block_words.lifted("user", 1)
        closure = await s.world.wire(ADMIN, blocks_api.Api, "blocks", "device", PHONE)
        assert set(closure.reasons) == {"admin_silent", "admin_notified"}


async def test_a_removed_device_of_the_admin_leaves_the_list_of_the_rest(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, DelDeviceCB(device_id=MINE, stage="ask"))
        await press(s, DelDeviceCB(device_id=MINE, stage="confirm"))
        body = bodies(s)[-1]
        assert f"<b>{mine_words.NAME}</b>" in body and DeviceCB(action="open", device_id=MINE).pack() not in datas(body)
