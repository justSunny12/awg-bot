"""«✏️ Изменить» профиля у администратора — эталоны 4.2.0 на стенде над собранной ролью сервера: экран правки
(с периодом и бессрочный без предела мест), имя (приглашение, итог, пустое, отмена), лимит устройств (пресеты,
пресет, ниже занятого, «✏️ Другое», своё число, не число, тумблер «не уведомлять»), лимит трафика (пресеты,
пресет, тумблер, «✏️ Другое», своё число). Уведомление владельцу о правке приходит от агента событием, его
доставляет цикл событий стенда.

Цена ошибки: администратор правит не тот профиль, видит старое значение после записи, владелец получает
уведомление при выключенном тумблере (или не получает при включённом), либо приглашение и ввод остаются в чате.
"""
from __future__ import annotations

import pytest

from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.proto.types import Bytes

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World

KS = WP.KS
READY = (start(""),)
NAME = READY + (press(f"c:edit_name:{KS}"),)
# кнопки экранов лимитов действуют в живом диалоге — экран открыт до нажатия
LIMIT = READY + (press(f"c:edit_limit:{KS}"),)
TRAFFIC = READY + (press(f"c:edit_traffic:{KS}"),)
DEVS_OTHER = LIMIT + (press(f"ps:cli_devs:{KS}:-1"),)
TRAFFIC_OTHER = TRAFFIC + (press(f"ps:cli_traffic:{KS}:-1"),)


async def forever(w: World) -> None:
    """Бессрочный профиль без предела мест (4.2.0: `_forever`)."""
    await WP.people(w)
    assert await P.owner(w, "Вечный", 2030, limit=0, kind="never") == WP.FOREVER


async def ks_traffic_50(w: World) -> None:
    """Предел трафика Ксюши 50 ГБ без уведомления (4.2.0: `_ks(traffic_limit=50 * GB)`)."""
    await WP.people(w)
    await w.wire(w.admin, traffic_api.Api, "traffic", "limit_profile_put", KS, Bytes(50 * P.G), False)


def _shot(sid: str, steps: tuple, world=WP.people, ready: tuple = READY) -> Shot:
    known = catalog.load("admin").get(sid)
    return Shot(sid, "admin", steps, world, known[0] if known else "", me=ADMIN, ready=ready)


SHOTS = (
    _shot("adm.cl.edit", (press(f"c:edit:{KS}"),)),
    _shot("adm.cl.edit.forever", (press(f"c:edit:{WP.FOREVER}"),), forever),
    _shot("adm.cl.name", (press(f"c:edit_name:{KS}"),)),
    _shot("adm.cl.name.done", (text("Ксения"),), ready=NAME),
    _shot("adm.cl.name.empty", (text("  "),), ready=NAME),
    _shot("adm.cl.name.cancel", (press(f"x:edit:{KS}"),), ready=NAME),
    _shot("adm.cl.limit", (press(f"c:edit_limit:{KS}"),)),
    _shot("adm.cl.limit.preset", (press(f"ps:cli_devs:{KS}:5"),), ready=LIMIT),
    _shot("adm.cl.limit.preset.low", (press(f"ps:cli_devs:{KS}:1"),), ready=LIMIT),
    _shot("adm.cl.limit.other", (press(f"ps:cli_devs:{KS}:-1"),), ready=LIMIT),
    _shot("adm.cl.limit.notify_off", (press(f"ps:cli_devs:{KS}:5"),),
          ready=READY + (press(f"c:edit_limit:{KS}"), press(f"c:ntf_cli_devs:{KS}"))),
    _shot("adm.cl.limit.other.done", (text("7"),), ready=DEVS_OTHER),
    _shot("adm.cl.limit.other.bad", (text("много"),), ready=DEVS_OTHER),
    _shot("adm.cl.traffic", (press(f"c:edit_traffic:{KS}"),)),
    _shot("adm.cl.traffic.preset", (press(f"ps:cli_traffic:{KS}:100"),), ready=TRAFFIC),
    _shot("adm.cl.traffic.notify_tgl", (press(f"c:ntf_cli_traffic:{KS}"),),
          ready=READY + (press(f"c:edit_traffic:{KS}"),)),
    _shot("adm.cl.traffic.other", (press(f"ps:cli_traffic:{KS}:-1"),), ks_traffic_50, ready=TRAFFIC),
    _shot("adm.cl.traffic.other.done", (text("70"),), ks_traffic_50, ready=TRAFFIC_OTHER),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_editing_a_profile_is_what_the_admin_saw_in_the_previous_version(shot, tmp_path, monkeypatch, sockdir):
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


async def test_a_name_longer_than_the_profile_takes_is_asked_again_and_the_name_stays(tmp_path, monkeypatch, sockdir):
    """Имя сверх границы договора агенту не уходит: переспрос служебным сообщением, имя профиля прежнее, диалог
    открыт — следующее имя принимается."""
    async with stand(tmp_path, monkeypatch, sockdir) as s:
        await take(_shot("adm.cl.name.long", (text("Я" * 65),), ready=NAME), s)
        assert (await _name(s.world)) == "Ксюша"
        await take(_shot("adm.cl.name.fits", (text("Я" * 64),), None, ready=()), s)
        assert (await _name(s.world)) == "Я" * 64


async def _name(w: World) -> str:
    got = await w.wire(w.admin, users_api.Api, "users", "get", KS)
    return str(got.name)
