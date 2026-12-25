"""Новый профиль, приглашение и удаление у администратора — эталоны 4.2.0 на стенде над собранной ролью сервера:
мастер (имя, пустое имя, устройства пресетом, «✏️ Другое», своим числом и не числом, трафик пресетом, «✏️ Другое» и
своим числом, сроки, приглашение, «✖️ Отмена», срок без мастера), новое приглашение ждущему профилю, подтверждение
удаления (два устройства, одно), удаление и частичное удаление — служба хоста не сняла пир одного устройства.

Цена ошибки: заведён не тот профиль (пределы и срок мимо выбранных), ссылка приглашения ведёт не туда или код
показан не тот, отмена и устаревший мастер оставляют живые кнопки, удаление молча оставляет профиль с работающим
устройством либо уверяет, что удалило.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices import api as devices_api
from awgbot.agent.users import api as users_api
from awgbot.proto.errors import RemoteError

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.pair import pair
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take, text
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.kit.world import ADMIN, World

KS, BR, PT = WP.KS, WP.BR, WP.PT
READY = (start(""),)
NEW = READY + (press("m:add_client"),)
ASKED = READY + (press(f"c:delete:{WP.KS}"),)        # «🗑 Удалить» — только из открытого подтверждения
NAMED = (text("Маша"),)
DEVS3 = NAMED + (press("ps:new_devs:0:3"),)
TRAFFIC100 = DEVS3 + (press("ps:new_traffic:0:100"),)


async def laptop_stuck(w: World) -> None:
    """Служба хоста не снимает пир «Ноутбука» Ксюши (4.2.0: `_delete_partial`)."""
    await WP.people(w)
    devs = (await w.wire(w.admin, devices_api.Api, "devices", "list", KS)).items
    (laptop,) = [d for d in devs if d.name == "Ноутбук"]
    w.agent.model.stuck.add(laptop.address)


ADDED = {"adm.new.change": "«изменить» у устройств: прочие ответы целы", "adm.new.changed": "новое имя — сразу срок",
         "adm.new.unlimited": "без лимитов: срок"}


def _shot(sid: str, steps: tuple, world=WP.people, ready: tuple = READY) -> Shot:
    known = catalog.load("admin").get(sid)
    return Shot(sid, "admin", steps, world, known[0] if known else ADDED.get(sid, ""), me=ADMIN, ready=ready)


# главная на экране — та же установка со шлюзом, что у главной администратора (замер, имя хоста, доступ через шлюзы)
MAINS = (
    _shot("adm.new.cancel", (press("x:main:0"),), None, ready=NEW),
    _shot("adm.new.stale", (press("p:month:create:0:1"),), None),
)
SHOTS = MAINS + (
    _shot("adm.new", (press("m:add_client"),)),
    _shot("adm.new.name.empty", (text("   "),), ready=NEW),
    _shot("adm.new.devs", NAMED, ready=NEW),
    _shot("adm.new.devs.ask", NAMED + (press("ps:new_devs:0:-1"),), ready=NEW),
    _shot("adm.new.devs.other", NAMED + (press("ps:new_devs:0:-1"), text("4")), ready=NEW),
    _shot("adm.new.devs.bad", NAMED + (press("ps:new_devs:0:-1"), text("семь")), ready=NEW),
    _shot("adm.new.traffic", DEVS3, ready=NEW),
    _shot("adm.new.traffic.other", DEVS3 + (press("ps:new_traffic:0:-1"),), ready=NEW),
    _shot("adm.new.traffic.typed", DEVS3 + (press("ps:new_traffic:0:-1"), text("70")), ready=NEW),
    _shot("adm.new.period", TRAFFIC100, ready=NEW),
    _shot("adm.new.change", TRAFFIC100 + (press("m:new_devs"),), ready=NEW),
    _shot("adm.new.changed", TRAFFIC100 + (press("m:new_name"), text("Глаша")), ready=NEW),
    _shot("adm.new.unlimited", NAMED + (press("ps:new_devs:0:0"), press("ps:new_traffic:0:0")), ready=NEW),
    _shot("adm.new.invite", TRAFFIC100 + (press("p:year:create:0:1"),), ready=NEW),
    _shot("adm.cl.regen", (press(f"c:regen_invite:{PT}"),)),
    _shot("adm.cl.delete", (press(f"c:delete:{KS}"),)),
    _shot("adm.cl.delete.one", (press(f"c:delete:{BR}"),)),
    _shot("adm.cl.delete.yes", (press(f"c:delete_yes:{KS}"),), ready=ASKED),
    _shot("adm.cl.delete.partial", (press(f"c:delete_yes:{KS}"),), laptop_stuck, ready=ASKED),
)


ALONE = SHOTS[len(MAINS):]


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_new_profile_invite_and_delete_are_what_the_admin_saw_in_the_previous_version(shot, tmp_path,
                                                                                           monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("shot", MAINS, ids=[s.id for s in MAINS])
async def test_leaving_the_wizard_shows_the_main_the_admin_saw_in_the_previous_version(shot, tmp_path, monkeypatch,
                                                                                      sockdir):
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await WP.main_carried(p)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})


async def test_the_new_profile_is_what_the_wizard_chose(tmp_path, monkeypatch, sockdir):
    """Мастер заводит один профиль с выбранными пределами, ждущий приглашения; его код открыт для предъявления."""
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await take(_shot("adm.new.invite", TRAFFIC100 + (press("p:year:create:0:1"),), ready=NEW), s)
        page = await s.world.wire(s.world.admin, users_api.Api, "users", "list", "name", 0, 200)
        (masha,) = [p for p in page.items if p.name == "Маша"]
        assert masha.state == "pending" and int(masha.device_limit) == 3


async def test_a_partial_delete_keeps_the_profile_and_its_stuck_device(tmp_path, monkeypatch, sockdir):
    """Пир не снят — профиль на месте с одним этим устройством; снятое снято."""
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await take(_shot("adm.cl.delete.partial", (press(f"c:delete_yes:{KS}"),), laptop_stuck, ready=ASKED), s)
        devs = (await s.world.wire(s.world.admin, devices_api.Api, "devices", "list", KS)).items
        assert [d.name for d in devs] == ["Ноутбук"]


async def test_a_deleted_profile_is_gone(tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await take(_shot("adm.cl.delete.yes", (press(f"c:delete_yes:{KS}"),), ready=ASKED), s)
        with pytest.raises(RemoteError):
            await s.world.wire(s.world.admin, users_api.Api, "users", "get", KS)
