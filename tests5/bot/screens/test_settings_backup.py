"""«💾 Бэкапы» администратора — эталоны на стенде над собранной ролью сервера: без ключевой фразы и с ней, автокопия
выключена, копии на e-mail, вопрос о ящике, день и час слоем, ключевая фраза в два шага; со шлюзом — на стенде двух
ролей. Фразу, ящик и настройки пишет сам администратор операциями, как из чата.

Цена ошибки: администратор думает, что копии идут, а фразы нет; видит не то расписание, что действует; фраза
осталась в чате; шлюз, чьих настроек нет в копии, не назван.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import CHANNEL, DAY, ENABLED
from awgbot.agent.notify.mail import api as mail_api
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.settings import api as settings_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_profiles as WPF
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, stand, start, take, text
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

PHRASE = "DUMMY-passphrase-1234"
OPEN = press("set:backup:open::")
READY = (start(""), press("set:root:open::"))
HERE = (*READY, OPEN)
ASK = press("set:backup:do:phrase:")
WHEN = press(f"set:backup:edit:{DAY.key}:")
PairWorld = Callable[[Pair], Awaitable[None]]


async def _set(w: World, *, phrase: bool, box: bool, conf: dict[str, str]) -> None:
    if box:
        await w.wire(w.admin, mail_api.Api, "notify.mail", "put",
                     Draft(login="admin@example.org", password="DUMMY", imap_host="imap.example.org", imap_port=993,
                           smtp_host="smtp.example.org", smtp_port=587))
    if phrase:
        await w.wire(w.admin, backups_api.Api, "backups", "phrase_set", PHRASE)
    for key, value in conf.items():
        await w.wire(w.admin, settings_api.Api, "settings", "set", key, value)


def held(conf: dict[str, str] | None = None, *, phrase: bool = True, box: bool = False) -> WorldFn:
    """Установка с людьми; `phrase` — ключевая фраза задана, `box` — ящик подключён, `conf` — записанные настройки."""
    async def build(w: World) -> None:
        await A.people(w)
        await _set(w, phrase=phrase, box=box, conf=conf or {})
        await A.finish(w)
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, steps: tuple, world: WorldFn | None, ready: tuple = READY, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


# подэкрана «🔐 Шифрование» больше нет: фраза — строкой раздела, ввод — слоем над ним
REMOVED = {"adm.set.backup.enc"}
SHOTS_ALONE = (
    _shot("adm.set.backup", (OPEN,), held(phrase=False), title="бэкапы: фразы нет — только «🔑 Задать ключевую фразу»"),
    _shot("adm.set.backup.phrase", (OPEN,), held()),
    _shot("adm.set.backup.off", (OPEN,), held({ENABLED.key: "false"})),
    _shot("adm.set.backup.email", (OPEN,), held({CHANNEL.key: "email"}, box=True)),
    _shot("adm.set.backup.channel", (press(f"set:backup:pick:{CHANNEL.key}:email"),), held(), HERE),
    _shot("adm.set.backup.when", (WHEN,), held(), HERE),
    _shot("adm.set.backup.when.done", (text("5 3"),), held(), (*HERE, WHEN)),
    _shot("adm.set.backup.when.bad", (text("31 12"),), held(), (*HERE, WHEN)),
    _shot("adm.set.backup.enc_set", (ASK,), held(phrase=False), HERE),
    _shot("adm.set.backup.enc_set.first", (text(PHRASE),), held(phrase=False), (*HERE, ASK)),
    _shot("adm.set.backup.enc_set.done", (text(PHRASE),), held(phrase=False), (*HERE, ASK, text(PHRASE))),
    _shot("adm.set.backup.enc_set.mismatch", (text("DUMMY-passphrase-9999"),), held(phrase=False),
          (*HERE, ASK, text(PHRASE))),
    _shot("adm.set.backup.enc_set.short", (text("DUMMY12"),), held(phrase=False), (*HERE, ASK)),
)


def gateway(*, phrase: bool) -> PairWorld:
    """Администратор и шлюз «NASPi», подключённый сопряжением; `phrase` — ключевая фраза задана."""
    async def build(p: Pair) -> None:
        w = p.server.world
        await A.base(w)
        await A.routing(w)
        await WPF._gateway(p)
        await _set(w, phrase=phrase, box=False, conf={})
        await W.seen(w, w.admin, "Admin")
    return build


OFFLINE = "бэкапы со шлюзом: шлюз не на связи — его настройки в копии на дату последней связи"
PAIRED: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.set.backup.nokey_gw", (OPEN,), None), gateway(phrase=False)),
    (_shot("adm.set.backup.gw", (OPEN,), None, title=OFFLINE), gateway(phrase=True)),
)
SHOTS = SHOTS_ALONE + tuple(c[0] for c in PAIRED)


@pytest.mark.parametrize("shot", SHOTS_ALONE, ids=[s.id for s in SHOTS_ALONE])
async def test_the_backups_are_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_backups_with_a_gateway_name_what_the_copy_lacks(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
        block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
