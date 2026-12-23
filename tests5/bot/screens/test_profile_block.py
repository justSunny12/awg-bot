"""Ручная блокировка профиля администратором — эталоны 4.2.0 на стенде двух ролей (карточка с трафиком через шлюзы
«NASPi»): экран блокировки с тумблерами приостановки и уведомления, блокировка с приостановкой и уведомлением
владельцу, тихая без приостановки, отмена; снятие — одной причины сразу, нескольких — выбором. Уведомление
владельцу приходит от агента событием, его доставляет цикл событий стенда.

Цена ошибки: тумблер переключает не то, профиль закрыт без приостановки (дни паузы горят) или владелец узнаёт о
тихой блокировке; снятие одной причины требует лишнего выбора, а «снять» снимает не ту.
"""
from __future__ import annotations

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit import world_profiles as WP
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

KS = WP.KS
READY = (start(""),)


async def ks_blocked_twice(p: Pair) -> None:
    """Ксюша закрыта администратором дважды — тихо и с уведомлением (4.2.0: `_ks_blocked_twice`)."""
    await WP.ks_blocked_carried(p)
    await P.block(p.server.world, KS, "admin_notified", None)


def _shot(sid: str, data: str, world, ready: tuple = READY) -> tuple[Shot, object]:
    return Shot(sid, "admin", (press(data),), None, catalog.load("admin")[sid][0], me=ADMIN, ready=ready), world


# «🔒 Заблокировать» действует только из открытого экрана блокировки
OPEN = READY + (press(f"bl:cli:menu_block:{KS}::-1"),)


CASES = (
    _shot("adm.cl.block", f"bl:cli:menu_block:{KS}::-1", WP.carried_late),
    _shot("adm.cl.block.pause_off", f"bl:cli:menu_block:{KS}:notified:-1", WP.carried_late),
    _shot("adm.cl.block.notify_off", f"bl:cli:menu_block:{KS}:silent:0", WP.carried_late),
    _shot("adm.cl.block.do", f"bl:cli:block:{KS}:notified:0", WP.carried_late, OPEN),
    _shot("adm.cl.block.silent", f"bl:cli:block:{KS}:silent:-1", WP.carried_late, OPEN),
    _shot("adm.cl.block.cancel", f"bl:cli:cancel:{KS}::-1", WP.carried_late),
    _shot("adm.cl.unblock.reasons", f"bl:cli:menu_unblock:{KS}::-1", ks_blocked_twice),
    _shot("adm.cl.unblock.one", f"bl:cli:menu_unblock:{KS}::-1", WP.ks_blocked_carried),
)
SHOTS = tuple(c[0] for c in CASES)       # для потолка «эталон без сценария»


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_blocking_a_profile_is_what_the_admin_saw_in_the_previous_version(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
