"""«🚚 Порт или подсеть» — эталоны на стенде над собранной ролью сервера: экран подготовки переезда, ввод своего порта и
подсети слоем с переспросом, подъём второго интерфейса и его отказ; «Переехать сейчас» со «Свой резолвер» — сюда же,
а когда переезд идёт, — «Сервер AWG» с причиной.

Цена ошибки: администратор видит не тот порт или подсеть, что уйдут в подъём; отказ подъёма без причины; экран
предлагает поднять интерфейс, когда переезд уже идёт.
"""
from __future__ import annotations

import pytest

from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit.shots import Shot, press, stand, take, text
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_settings import DOMAIN, held, opened


def _shot(sid: str, steps: tuple, *, ready: tuple, title: str = "", moving: bool = False) -> Shot:
    return Shot(sid, "admin", steps, held(DOMAIN, moving=moving), title or catalog.load("admin")[sid][0], me=ADMIN,
                ready=ready)


OPEN, PORT, SUBNET, GO = ("set:mig_prep:open::", "set:mig_prep:edit:port:", "set:mig_prep:edit:subnet:",
                          "set:mig_prep:do:go:")
HERE = (*opened("srv"), press(OPEN))
RESOLVER = (*opened("srv"), press("set:dns:open::"))
# своей подсети у 4.2.0 не было: вводили только порт
ADDED = {"adm.set.mig_prep.subnet", "adm.set.mig_prep.subnet.done", "adm.set.mig_prep.subnet.bad",
         "adm.set.mig_prep.subnet.public"}
SHOTS = (
    _shot("adm.set.mig_prep", (press(OPEN),), ready=opened("srv")),
    _shot("adm.set.mig_prep.port", (press(PORT),), ready=HERE),
    _shot("adm.set.mig_prep.port.done", (text("443"),), ready=(*HERE, press(PORT))),
    _shot("adm.set.mig_prep.port.bad", (text("abc"),), ready=(*HERE, press(PORT))),
    _shot("adm.set.mig_prep.subnet", (press(SUBNET),), ready=(*HERE, press(PORT), text("443")),
          title="своя подсеть: приглашение, введённый порт остаётся"),
    _shot("adm.set.mig_prep.subnet.done", (text("10.20.30"),), ready=(*HERE, press(PORT), text("443"), press(SUBNET)),
          title="своя подсеть: экран с портом и подсетью"),
    _shot("adm.set.mig_prep.subnet.bad", (text("10.20.30.0/16"),), ready=(*HERE, press(SUBNET)),
          title="своя подсеть: маска не /24 — переспрос"),
    _shot("adm.set.mig_prep.subnet.public", (text("203.0.113.0/24"),), ready=(*HERE, press(SUBNET)),
          title="своя подсеть: не частная — переспрос"),
    _shot("adm.set.mig_prep.go", (press(GO),), ready=(*HERE, press(PORT), text("443"), press(SUBNET), text("10.20.30")),
          title="подготовка переезда: интерфейс поднят на своём порту в своей подсети"),
    _shot("adm.set.mig_prep.go.fail", (press(GO),), ready=(*HERE, press(SUBNET), text("10.8.1"))),
    _shot("adm.set.dns.now", (press("set:dns:do:now:"),), ready=RESOLVER),
    _shot("adm.set.dns.now.blocked", (press("set:dns:do:now:"),), ready=RESOLVER, moving=True),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_move_preparation_is_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
