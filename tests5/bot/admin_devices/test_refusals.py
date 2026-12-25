"""Отказы агента действиям карточки устройства администратора. Исход неизвестен у добавочного действия (перенос,
заведение) — экран-цель, прочитанный заново, с отказом (у заведения профилю — слоем над карточкой), и диалог закрыт: повтор той же кнопкой или тем же вводом агента не
зовёт. Отказ `busy` перезаписи (имя) оставляет диалог живым — повтор ввода проходит. Устройство удалили, пока экран
висел, — всплывашка «устройства нет» у каждого действия. Предел выше предела профиля — отказ с нынешним пределом
профиля из отказа: пресету — всплывашкой, вводу — переспросом под живым диалогом.

Цена ошибки: перенос со слотом или новое устройство повтором после потерянного ответа; потерянный ввод после
занятости агента; «внутренняя ошибка» вместо «устройства нет»; предел, записанный выше предела профиля.
"""
from __future__ import annotations

from html import escape
from typing import Any

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE
from awgbot.agent.traffic import api as traffic_api
from awgbot.bot import dialog, errors, outcome
from awgbot.bot.callbacks import AdminSelfCB, BlockCB, ClientCB, DelDeviceCB, DeviceCB, PresetCB, ReassignCB
from awgbot.bot.devices.read import GONE
from awgbot.bot.handlers.admin.devices import card
from awgbot.proto.errors import ApiError
from awgbot.render.devices import creation
from awgbot.render.textfmt.atoms import fail
from tests5.bot.admin_devices._stand import (ADMIN, admin_on, device, dialog_of, press, say, shown, spy, toasts,
                                             usage)
from tests5.bot.screens.kit import world_devices as WD

KS, G = WD.KS, 1024 ** 3


def _d(action: str, n: int) -> DeviceCB:
    return DeviceCB(action=action, device_id=n)


@pytest.mark.parametrize("slot", [False, True], ids=["move", "move-slot"])
async def test_a_move_with_unknown_outcome_shows_the_card_anew_and_closes_the_dialog(slot, tmp_path, monkeypatch,
                                                                                     sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir, WD.people_devices) as s:
        await press(s, _d("reassign", 6))
        to = WD.BR if slot else KS
        if slot:
            await press(s, ReassignCB(device_id=6, client_id=to, stage="go"))
        seen = spy(monkeypatch, {"devices.move": [ApiError("timeout", {})]})
        button = ReassignCB(device_id=6, client_id=to, stage="slot_yes" if slot else "go")
        s.bot.tg.calls.clear()
        await press(s, button)
        assert shown(s)[0].startswith(errors.line("timeout") + "\n\n"), shown(s)
        assert dialog.KEY not in await dialog_of(s)
        await press(s, button)
        assert seen.count("devices.move") == 1, "повтор не зовёт агента"


@pytest.mark.parametrize("ready", [(AdminSelfCB(action="add"),), (ClientCB(action="add_device", client_id=KS),)],
                         ids=["self", "profile"])
async def test_an_add_with_unknown_outcome_closes_the_dialog(ready, tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        for step in ready:
            await press(s, step)
        seen = spy(monkeypatch, {"devices.add": [ApiError("timeout", {})]})
        s.bot.tg.calls.clear()
        await say(s, "iPad")
        # себе — строкой над экраном прежнего вида; профилю — слоем отказа над карточкой (богатое сообщение)
        rich = [m.rich_message.html for name, m in s.bot.tg.calls if getattr(m, "rich_message", None) is not None]
        line = errors.line("timeout")
        assert any(t.startswith(line) for t in shown(s)) or any(escape(line, quote=False) in h for h in rich), (
            shown(s), rich)
        await say(s, "iPad")
        assert seen.count("devices.add") == 1


async def test_a_busy_agent_keeps_the_name_dialog(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, _d("edit_name", 3))
        seen = spy(monkeypatch, {"devices.rename": [ApiError("busy", {})]})
        await say(s, "Новое")
        assert (await device(s, 3)).name != "Новое"
        await say(s, "Новое")
        assert seen.count("devices.rename") == 2 and (await device(s, 3)).name == "Новое"


def _bl(action: str, n: int, kind: str = "") -> BlockCB:
    return BlockCB(target="dev", action=action, ref=n, kind=kind)


GONE_CASES = {
    "card": ((), _d("open", 3)),
    "name": ((), _d("edit_name", 3)),
    "limit": ((), _d("edit_traffic", 3)),
    "preset": ((_d("edit_traffic", 3),), PresetCB(kind="devlimit", ref=3, val=50)),
    "move": ((), _d("reassign", 3)),
    "move-go": ((_d("reassign", 3),), ReassignCB(device_id=3, client_id=WD.BR + 1, stage="go")),
    "block-menu": ((), _bl("menu_block", 3)),
    "block": ((_bl("menu_block", 3),), _bl("block", 3, "notified")),
    "unblock": ((), _bl("menu_unblock", 3)),
    "delete-ask": ((), DelDeviceCB(device_id=3, stage="ask")),
    "delete": ((DelDeviceCB(device_id=3, stage="ask"),), DelDeviceCB(device_id=3, stage="confirm")),
}


@pytest.mark.parametrize("case", GONE_CASES, ids=list(GONE_CASES))
async def test_a_device_removed_meanwhile_is_said_gone(case, tmp_path, monkeypatch, sockdir):
    ready, button = GONE_CASES[case]
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, _d("open", 3))
        for step in ready:
            await press(s, step)
        await s.world.wire(ADMIN, devices_api.Api, "devices", "remove", 3)
        s.bot.tg.calls.clear()
        await press(s, button)
        assert any(GONE[NO_DEVICE] in t for t in toasts(s)), toasts(s)


async def _capped(s) -> None:
    await s.world.wire(ADMIN, traffic_api.Api, "traffic", "limit_profile_put", KS, 30 * G, False)


async def test_a_preset_above_the_profile_is_refused_with_the_present_cap(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, _d("edit_traffic", 3))
        await _capped(s)                                 # предел профиля поставили, пока висели пресеты
        s.bot.tg.calls.clear()
        await press(s, PresetCB(kind="devlimit", ref=3, val=50))
        assert fail(creation.over(30 * G)) in toasts(s) and int((await usage(s, 3)).limit) == 0


async def test_a_number_above_the_profile_asks_again_under_the_live_dialog(tmp_path, monkeypatch, sockdir):
    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await press(s, _d("edit_traffic", 3))
        await press(s, PresetCB(kind="devlimit", ref=3, val=-1))
        await _capped(s)
        s.bot.tg.calls.clear()
        await say(s, "50")
        assert fail(creation.over(30 * G)) in shown(s) and int((await usage(s, 3)).limit) == 0
        await say(s, "20")
        assert int((await usage(s, 3)).limit) == 20 * G


async def test_a_block_with_nothing_built_leaves_the_escaped_words_of_the_toast(tmp_path, monkeypatch, sockdir):
    """Блокировка исполнена, а ни карточка, ни главная не собрались: след — слова всплывашки, имя в них — текст."""
    async def nothing(*_: Any, **__: Any) -> None:
        return None

    async with admin_on(tmp_path, monkeypatch, sockdir) as s:
        await s.world.wire(ADMIN, devices_api.Api, "devices", "rename", 3, "Tom & <Jerry>")
        await press(s, _bl("menu_block", 3))
        monkeypatch.setattr(card, "parts", nothing)
        monkeypatch.setattr(outcome, "_main", nothing)
        s.bot.tg.calls.clear()
        await press(s, _bl("block", 3, "notified"))
        said = toasts(s)[0]
        assert "Tom & <Jerry>" in said and shown(s)[0] == escape(said, quote=False)
