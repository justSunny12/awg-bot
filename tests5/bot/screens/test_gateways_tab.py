"""Вкладка «🛰» под экранами администратора — одна на все: доступ через шлюзы развёрнут, а шлюзов ещё нет — она есть под
каждым; не развёрнут — нет ни под одним. Стенд — собранная роль сервера, экраны открыты нажатиями.

Цена ошибки: вкладка появляется на главной и пропадает в карточке профиля — человек не находит, где подключить шлюз.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import ClientCB, DeviceCB, Menu, SetCB
from awgbot.bot.keyboards.gateways import terms as kb
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, Stand, run, stand, start
from tests5.bot.screens.kit.world import ADMIN, World

TAB = kb.root().pack()
PHONE = 3                                      # первое устройство Ксюши
SCREENS = [Menu(action=a) for a in ("main", "clients", "online", "expiring", "traffic", "devices", "unassigned", "migration")] \
    + [ClientCB(action=a, client_id=WP.KS) for a in ("open", "devices", "traffic", "mig")] \
    + [DeviceCB(action=a, device_id=PHONE) for a in ("open", "reassign")] + [SetCB(sec=s) for s in ("root", "notify")]


def _world(deployed: bool):
    async def build(w: World) -> None:
        await A.people(w)
        if deployed:
            await A.routing(w, enabled=False)
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def _under(s: Stand) -> list[str]:
    markup = s.bot.tg.chats[ADMIN][s.bot.live(ADMIN)]["kb"]
    return [b.callback_data for row in markup.inline_keyboard for b in row]


@pytest.mark.parametrize("deployed", [True, False])
async def test_the_tab_is_the_same_under_every_screen(tmp_path, monkeypatch, sockdir, deployed):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await run(Shot("tab", "admin", (start(""),), _world(deployed), "вкладка", me=ADMIN), s)
        wrong = []
        for at in SCREENS:
            await s.bot.press(ADMIN, at.pack())
            if (TAB in _under(s)) is not deployed:
                wrong.append(at.pack())
        assert not wrong
