"""«💾 Сделать сейчас» в «Бэкапах» — эталоны на стенде над собранной ролью сервера: копия файлом в чат, письмом на
ящик и во время смены ключей линка шлюза (стенд двух ролей). Копию снимает настоящий модуль копий над выгрузкой набора
`backup` службы хоста стенда (`host_copy.CopyHost`); сеть почты — подставная по протоколу модуля.

Подпись копии при пятнадцати шлюзах не на связи — в пределе Telegram — проверяет поведение
(`tests5/bot/settings/test_backup_now.py`): стенд пары поднимает один или два шлюза, каждый своим процессом, —
пятнадцати слотов с прошлой связью ему не собрать.

Цена ошибки: администратор думает, что копия ушла, а файла нет; письмо ушло, а ход говорит «в чат»; копия во время смены
ключей снята с ключами, которых через минуту не будет.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.backups.model import CHANNEL
from awgbot.agent.slots import api as slots_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_profiles as WPF
from tests5.bot.screens.kit.host_copy import CopyHost
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_settings_backup import HERE, _set
from tests5.service.notify._make import FakeNet

NOW = press("set:backup:do:now:")
PairWorld = Callable[[Pair], Awaitable[None]]


def held(*, mail: bool = False) -> WorldFn:
    """Установка с людьми и ключевой фразой; `mail` — копии идут на подключённый ящик."""
    async def build(w: World) -> None:
        CopyHost().plug(w.agent.host)
        await A.people(w)
        await _set(w, phrase=True, box=mail, conf={CHANNEL.key: "email"} if mail else {})
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, world: WorldFn | None) -> Shot:
    return Shot(sid, "admin", (NOW,), world, catalog.load("admin")[sid][0], me=ADMIN, ready=HERE)


async def rekeying(p: Pair) -> None:
    """Шлюз «NASPi» подключён, администратор начал смену ключей его линка: шлюз её ещё не закрепил."""
    w = p.server.world
    CopyHost().plug(w.agent.host)
    await A.base(w)
    await A.routing(w)
    await WPF._gateway(p)
    await _set(w, phrase=True, box=False, conf={})
    await w.wire(w.admin, slots_api.Api, "slots", "rekey", 1)
    await W.seen(w, w.admin, "Admin")


# эталон 4.2.0 при пятнадцати шлюзах не на связи: стенду его не собрать (выше), а «настроек бота шлюза» под копией в
# 5.0.0 нет — предел подписи проверяет поведение
REMOVED = {"adm.set.backup.now.many"}
ALONE = (_shot("adm.set.backup.now", held()), _shot("adm.set.backup.now.email", held(mail=True)))
PAIRED: tuple[tuple[Shot, PairWorld], ...] = ((_shot("adm.set.backup.now.rekey", None), rekeying),)
SHOTS = ALONE + tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("shot", ALONE, ids=[s.id for s in ALONE])
async def test_the_copy_now_is_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone, nets={"notify.mail": FakeNet()}) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_copy_now_waits_for_the_link_keys(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
        block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
