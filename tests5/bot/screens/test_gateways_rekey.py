"""«🔑 Ключи линка» администратора — эталоны на стенде двух ролей: шлюзы подключены сопряжением; один — сразу вопрос над
«🔧 Сервисом», два — выбор с подписью места, вопрос у активного (без резерва, с лежащим и с живым резервом) и у
резервного, смена, которая ждёт этот и другой шлюз, — вопросом об отзыве, отзыв и строка карточки, «Отмена», начало смены на связи и без неё. Карточка
устройства-шлюза без слота — на стенде одной роли: отметку шлюза ставит исполнитель модуля устройств, как его ставит
модуль слотов.

Цена ошибки: вопрос у шлюза, который несёт трафик, не говорит об обрыве РФ-доступа; «ключи ушли», когда шлюза нет на
связи; у двойника шлюза — кнопки действий.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.slots import api as slots_api
from awgbot.bot.callbacks import CancelCB, DeviceCB, GwSlotCB
from awgbot.bot.keyboards.gateways import rekey as kb
from awgbot.bot.keyboards.gateways import terms as gwkb
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WPR
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_gateways_setup import gateways

PairWorld = Callable[[Pair], Awaitable[None]]
HOME = (start(""),)
PICK = press(kb.at(kb.PICK).pack())
ASK1, ASK2 = press(kb.at(kb.ASK, 1).pack()), press(kb.at(kb.ASK, 2).pack())
YES1 = press(kb.at(kb.YES, 1).pack())
RECALL1 = press(kb.at(kb.RECALL_YES, 1).pack())
CHOICE = (*HOME, PICK)


def _shot(sid: str, steps: tuple, ready: tuple = HOME, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, None, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


async def _rekey(p: Pair) -> None:
    """Смена ключей у первого шлюза начата без связи: она ждёт его и идёт, пока он не появится."""
    w = p.server.world
    await w.wire(w.admin, slots_api.Api, "slots", "rekey", 1)


def _up(world: PairWorld) -> PairWorld:
    """Один шлюз жив серию тактов: трафик несёт он."""
    async def build(p: Pair) -> None:
        await world(p)
        await WP.alive(p)
    return build


def _down(world: PairWorld) -> PairWorld:
    async def build(p: Pair) -> None:
        await world(p)
        await WP.fall(p, [1], 3)
    return build


# у 4.2.0 не было: совет при живом резерве он давал на экране выбора, отдельного эталона вопроса с советом не было
ADDED = {"adm.lk.ask.live", "adm.lk.recall", "adm.lk.recall.card"}
REMOVED = {
    # агента шлюза ниже нужной версии в 5.0.0 нет: шлюз другой линии выпусков — отказ `line`, проверен поведением
    "adm.lk.yes.refused",
    # бота шлюза в 5.0.0 нет; карточка устройства-шлюза со слотом — экран устройств, шлюз в нём — дверью в его карточку
    "adm.gw.dev.nobot",
}
ONE, TWO = _up(gateways()), gateways(2)
# (снимок, мир, шлюзов, что сделать без связи до снимка, снимать на связи)
CASES: tuple[tuple[Shot, PairWorld, int, PairWorld | None, bool], ...] = (
    (_shot("adm.lk.pick.one", (PICK,), title="один шлюз — сразу вопрос над «🔧 Сервис»"), ONE, 1, None, False),
    (_shot("adm.lk.pick.two", (PICK,), title="два шлюза — выбор, подпись места второй колонкой"),
     gateways(2, label="дача"), 2, None, False),
    (_shot("adm.lk.pick.two.back", (press("set:svc:open::"),), CHOICE, "шаг пути «Сервис» с выбора — в «🔧 Сервис»"),
     TWO, 2, None, False),
    (_shot("adm.lk.ask", (ASK1,), title="смена ключей единственного шлюза — РФ-доступ прервётся"), ONE, 1, None, False),
    (_shot("adm.lk.ask.standby_down", (ASK1,), CHOICE), _down(TWO), 2, None, False),
    (_shot("adm.lk.ask.reserve", (ASK2,), CHOICE), TWO, 2, None, False),
    (_shot("adm.lk.ask.live", (ASK1,), CHOICE, "активный шлюз при живом резерве — совет сначала сделать активным резерв"),
     TWO, 2, None, False),
    (_shot("adm.lk.ask.busy", (ASK1,), title="новые ключи этого шлюза ждут его — вопрос об отзыве"), ONE, 1, _rekey, False),
    (_shot("adm.lk.ask.other", (ASK2,), title="ждут ключи другого шлюза — вопрос об их отзыве"), TWO, 2, _rekey, False),
    (_shot("adm.lk.recall", (RECALL1,), (*CHOICE, ASK1), "«↩️ Отозвать» — прежний экран и окно"), TWO, 2, _rekey, False),
    (_shot("adm.lk.recall.card", (press(GwSlotCB(action=gwkb.CARD, slot=1).pack()),), title="карточка шлюза, которого ждут новые "
           "ключи — строка с отзывом"), TWO, 2, _rekey, False),
    (_shot("adm.lk.ask.cancel", (press(CancelCB(kind=kb.KIND).pack()),), (*CHOICE, ASK2), "«Отмена» вопроса — снова выбор"),
     TWO, 2, None, False),
    (_shot("adm.lk.yes", (YES1,), CHOICE, "«🔑 Сменить», шлюз на связи — «🔧 Сервис» и окно"), ONE, 1, None, True),
    (_shot("adm.lk.yes.offline", (YES1,), CHOICE, "«🔑 Сменить», шлюза нет на связи — ключи уйдут, когда он появится"),
     ONE, 1, None, False),
    (_shot("adm.lk.ask.label", (PICK,), title="у шлюза подпись места — она в вопросе"), _up(gateways(label="север")), 1, None,
     False),
)
TWIN = _shot("adm.gw.dev.noslot", (), title="карточка устройства-шлюза без слота — факты, действий нет")
SHOTS = tuple(c[0] for c in CASES) + (TWIN,)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_link_keys_are_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, world, count, after, live = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, gateways=count, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            if live:
                block = await take(shot, p.server)
        if not live:
            if after is not None:
                await after(p)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})


async def test_a_gateway_device_without_a_slot(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=TWIN.zone) as s:
        w = s.world
        await WPR.quiet(w)
        dev = await P.device(w, w.admin, A.ADM, A.GATEWAY)
        w.inner("devices").gateway_put(dev.id, True)
        got = await w.wire(w.admin, devices_api.Api, "devices", "get", dev.id)
        assert got.gateway
        await W.seen(w, w.admin, "Admin")
        shot = replace(TWIN, steps=(press(DeviceCB(action="open", device_id=int(dev.id)).pack()),))
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
