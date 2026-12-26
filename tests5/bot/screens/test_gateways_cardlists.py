"""«🗺 Подсети» и «🛰 Расхождения конфигурации» шлюза — эталоны: шлюз подключён сопряжением на стенде двух ролей (с
локальной подсетью и VPN за шлюзом, без подсетей), экраны открыты ссылками отправленных сообщений; шлюза нет — на стенде
одной роли.

Цена ошибки: ссылка из уведомления или карточки прежнего выпуска — главная или внутренняя ошибка вместо экрана; подсеть
шлюза без адреса в туннеле, который раздал сервер; «конфигурация актуальна» не о том шлюзе.
"""
from __future__ import annotations

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.pair import pair
from tests5.bot.screens.kit.shots import Shot, stand, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_gateways_card import PairWorld, _alone, joined

HOME = (start(""),)


def _shot(sid: str, steps: tuple, title: str) -> Shot:
    return Shot(sid, "admin", steps, None, title, me=ADMIN, ready=HOME)


REMOVED = {
    # карточка шлюза — её эталоны (adm.gw.card*): дверь к подсетям вне туннеля и к хвосту адресов в туннеле, соседи по
    # связи подсетей — не на карточке; что дверь ведёт сюда — tests5/bot/gateways/test_card.py и test_cardlists.py
    "adm.list.gwnets.card", "adm.list.gwpeers.card", "adm.list.gwpeers.card1",
    # стенд двух ролей держит шлюз с одной подсетью: 64 подсети и подсети вне туннеля стенд не собирает (правка подсетей
    # их не берёт) — страницы, память страницы, причины каждого вида, выключенные адреса в туннеле и не вставшая таблица —
    # test_cardlists.py; «⬅️ Назад» на экране нет — путь шагами, ссылка ещё раз — тот же экран
    "adm.list.gwnets.p2", "adm.list.gwnets.p3", "adm.list.gwnets.back", "adm.list.gwnets.again",
    # у связи подсетей одного шлюза своего экрана нет: ссылка открывает его подсети (adm.list.gwpeers), связь всех шлюзов
    # и почему её нет — «🔗 Связь подсетей» (adm.list.peernets.*)
    "adm.list.gwpeers.none", "adm.list.gwpeers.transit_off", "adm.list.gwpeers.space_off",
    # уведомление о расхождении — слова render/gateway/drift.py, не экран; расхождение на стенде двух ролей не собрать:
    # шлюз модели применяет каждый документ — настройки словами уведомления, устройства группами и страницами, шлюз не на
    # связи — test_cardlists.py; «⬅️ Назад» на экране нет — путь шагами
    "adm.list.drift.note", "adm.list.drift", "adm.list.drift.p2", "adm.list.drift.back",
}
SHOTS_ALONE = (
    _shot("adm.list.gwnets.gone", (start("list-gwnets-9"),), "/start list-gwnets-9 — шлюза нет: главная"),
    _shot("adm.list.drift.gone", (start("list-drift-7-n"),), "/start list-drift-7-n — шлюза нет: главная"),
)
PAIRED: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.list.gwnets", (start("list-gwnets-1"),),
           "/start list-gwnets-1 — подсеть шлюза и её адрес в туннеле"), joined(transit=True)),
    (_shot("adm.list.gwnets.empty", (start("list-gwnets-1"),), "у шлюза подсетей нет — сказано словами"), joined()),
    (_shot("adm.list.gwpeers", (start("list-gwpeers-1"),),
           "/start list-gwpeers-1 прежнего выпуска — подсети шлюза"), joined(transit=True)),
    (_shot("adm.list.drift.empty", (start("list-drift-1-n"),),
           "/start list-drift-1-n — расхождений сейчас нет, новым сообщением"), joined()),
)
SHOTS = SHOTS_ALONE + tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("shot", SHOTS_ALONE, ids=[s.id for s in SHOTS_ALONE])
async def test_a_link_to_a_gateway_that_is_not_there(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        await _alone(s.world)
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_lists_of_a_joined_gateway(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
