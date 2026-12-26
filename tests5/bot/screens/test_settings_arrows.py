"""«📊 ↑ и ↓ у трафика» — эталоны на стенде над собранной ролью сервера: тумблер в «🔧 Сервис» туда и обратно, затем
трафик частями на карточке профиля, карточке устройства, «Трафике» и трафике профиля; пользователь и гость при
включённой настройке разбивки не видят.

Выключенная настройка эталонов этих экранов не меняет: их снимают свои модули.

Цена ошибки: включённая разбивка не доходит до экранов или числа в скобках — в другой единице, чем объём перед ними;
↑ и ↓ перепутаны; разбивка уходит пользователю и гостю, которым показ администратора не предназначен.
"""
from __future__ import annotations

import pytest

from awgbot.bot.store import meta
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.shots import Shot, WorldFn, elsewhere, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_holder_main import artyom
from tests5.bot.screens.test_settings import held, opened

HOST = {"app.timezone": ""}
ON, OFF = "set:svc:do:arrows:on", "set:svc:do:arrows:off"
KS, KS_TG, KS_PHONE = 3, 2001, 3                          # Ксюша типичной установки: профиль, Telegram, телефон
SVC = opened("svc")
TURNED = (*SVC, press(ON))
# у 4.2.0 разбивка была всегда и без настройки: тумблера и экранов «с разбивкой по выбору» в её наборе нет
ADDED = {"adm.set.svc.arrows", "adm.set.svc.arrows.off", "adm.set.svc.arrows.cl", "adm.set.svc.arrows.dev",
         "adm.set.svc.arrows.traffic", "adm.set.svc.arrows.trdev"}


def _shot(sid: str, steps: tuple, title: str, ready: tuple = TURNED, world: WorldFn | None = None) -> Shot:
    return Shot(sid, "admin", steps, world or held(HOST), title, me=ADMIN, ready=ready)


SHOTS = (
    _shot("adm.set.svc.arrows", (press(ON),), "сервис: ↑ и ↓ у трафика включены", ready=SVC),
    _shot("adm.set.svc.arrows.off", (press(OFF),), "сервис: ↑ и ↓ у трафика выключены обратно"),
    _shot("adm.set.svc.arrows.cl", (press(f"c:open:{KS}"),), "карточка профиля: трафик с ↑ и ↓"),
    _shot("adm.set.svc.arrows.dev", (press(f"d:open:{KS_PHONE}"),), "карточка устройства: трафик с ↑ и ↓"),
    _shot("adm.set.svc.arrows.traffic", (press("m:traffic"),), "трафик за месяц: итог и профили с ↑ и ↓"),
    _shot("adm.set.svc.arrows.trdev", (press(f"c:traffic:{KS}"),), "трафик профиля: итог и устройства с ↑ и ↓"),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_the_arrows_are_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


# администратор включил разбивку в своём чате, затем человек открывает свои экраны с трафиком
BY_ADMIN = (elsewhere(ADMIN, start("")), elsewhere(ADMIN, press(ON)))
OTHERS = (
    Shot("cl.arrows", "client", (start(""), press(f"d:open:{KS_PHONE}")), held(HOST), me=KS_TG, ready=BY_ADMIN),
    Shot("gst.arrows", "guest", (start(""), press("fr:open:1")), artyom(usage=(P.G, P.G // 2)), me=P.GUEST,
         ready=BY_ADMIN),
)


@pytest.mark.parametrize("shot", OTHERS, ids=[s.id for s in OTHERS])
async def test_a_user_and_a_guest_never_see_the_arrows(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
        assert await s.bot.db.run(meta.arrows) is True, "разбивку не включили — проверка пуста"
    assert "📊" in block and "↑" not in block and "↓" not in block
