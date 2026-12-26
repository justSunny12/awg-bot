"""Карточка шлюза администратора — эталоны: шлюз подключён сопряжением на стенде двух ролей (несёт трафик, в резерве, с
VPN за шлюзом, с подписью места, без связи), пинг значением-кнопкой, ссылки `gw-N` из сообщений; шлюза нет — на
стенде одной роли. Что говорит агент самого шлюза — нагрузка, здоровье, диски — снято его монитором на хосте модели.

Цена ошибки: карточка молчащего шлюза выглядит здоровой; резерв подписан несущим трафик; ссылка на снятый шлюз —
внутренняя ошибка.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.slots import api as slots_api
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, stand, start, take
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.kit.world_updates import Releases
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура
from tests5.bot.screens.test_pair_gateway import _panel

PairWorld = Callable[[Pair], Awaitable[None]]
HOME = (start(""),)
CARD = "gws:card:1:"


def _shot(sid: str, steps: tuple, ready: tuple = HOME, title: str = "") -> Shot:
    return Shot(sid, "admin", steps, None, title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


def joined(*, transit: bool = False, standby: bool = False, label: str = "") -> PairWorld:
    """Шлюз подключён сопряжением, доступ через шлюзы развёрнут, монитор шлюза замерил хост; `standby` — второй шлюз
    пары в резерве (карточка — его), `transit` — VPN за шлюзом включён, `label` — подпись места."""
    async def build(p: Pair) -> None:
        slot = await _panel(p, transit=transit, carry=True, at=1 if standby else 0)
        w = p.server.world
        if label:
            await w.wire(w.admin, slots_api.Api, "slots", "label", slot, label)
        await W.seen(w, w.admin, "Admin")
    return build


async def _alone(w: World) -> None:
    await A.people(w)
    await A.finish(w)
    await W.seen(w, w.admin, "Admin")


# у 4.2.0 не было: карточка шлюза, который не на связи, — нагрузка и здоровье не узнать
ADDED = {"adm.gw.card.nolink"}
REMOVED = {
    # бота шлюза и его токена в 5.0.0 нет: шлюз без бота, вызовы — через сервер
    "adm.gw.card.bot", "adm.gw.card.nobot", "adm.gw.card.bot.username", "adm.gw.card.token_replaced", "adm.gw.card.snapbot",
    "adm.gw.card.snapbot.renamed", "adm.gw.card.snapbot.gone", "adm.gw.card.snapbot.token", "adm.gtk.pick.one",
    "adm.gtk.pick.two", "adm.gtk.ask", "adm.gtk.cancel", "adm.gtk.refused", "adm.gtk.refused.taken", "adm.gtk.done.newbot",
    "adm.gtk.done", "adm.gtk.done.offline",
    # предпочтительного шлюза при холодном старте нет: несущий выбирает маршрутизация
    "adm.gw.pref", "adm.gw.pref.clear", "adm.link.gw.pref",
    # файла первого применения у шлюза без бота нет — и кнопки «Карточка шлюза» под ним
    "adm.gw.bundle.card", "adm.gw.bundle.card.gone",
    # копия настроек, свои списки, документ конфигурации, смена ключей, канал, соседи и судьба SMB у соседа — не на
    # карточке: об отклонениях говорят уведомления, службы SMB — числами в блоке «Сеть и диск»
    "adm.gw.card.keep", "adm.gw.card.keep.asked", "adm.gw.card.own.pending", "adm.gw.card.own.applied",
    "adm.gw.card.own.refused", "adm.gw.card.own.refused.bare", "adm.gw.card.own.broken", "adm.gw.card.own.broken.escaped",
    "adm.gw.card.own.old_agent", "adm.gw.card.own.off", "adm.gw.card.peers", "adm.gw.card.peers.more",
    "adm.gw.card.same_lan", "adm.gw.card.smb.pending", "adm.gw.card.smb.ok", "adm.gw.card.smb.refused",
    "adm.gw.card.smb.own", "adm.gw.card.smb.refused.bare", "adm.gw.card.smb.escaped", "adm.gw.card.smb.broken",
    "adm.gw.card.smb.broken.escaped", "adm.gw.card.smb.off", "adm.gw.card.smb.tunnel", "adm.gw.card.smb.tunnel.peers",
    "adm.gw.card.smb.tunnel.one", "adm.gw.card.ch.live", "adm.gw.card.ch.dead", "adm.gw.card.ch.old_agent",
    "adm.gw.card.ch.generation", "adm.gw.card.ch.html", "adm.gw.card.ch.long_version", "adm.gw.card.ch.clock",
    "adm.gw.card.ch.peer_missing", "adm.gw.card.ch.peer_ok", "adm.gw.card.cfg.actual", "adm.gw.card.cfg.delivering",
    "adm.gw.card.cfg.refused", "adm.gw.card.cfg.drift.dead", "adm.gw.card.cfg.wait", "adm.gw.card.cfg.more",
    "adm.gw.card.cfg.agent32", "adm.gw.card.cfg.more.zone", "adm.gw.card.rekey.asked", "adm.gw.card.rekey.staged",
    "adm.gw.card.rekey.switched", "adm.gw.card.uplink.wait", "adm.gw.card.uplink.declined", "adm.gw.card.rekey.declined",
    "adm.gw.card.rekey.auto", "adm.gw.card.i1.failed", "adm.gw.card.uplink.err",
    # подсети вне адресов в туннеле — одной строкой-дверью в список подсетей, их причины — там
    "adm.gw.card.lan.space", "adm.gw.card.lan.clash", "adm.gw.card.lan.off", "adm.gw.card.lan.blocks_link",
    "adm.gw.card.lan.failed", "adm.gw.card.lan.issues.more",
    # «SMB в туннеле» — не тумблер: записи администратору ставятся сами, что мешает им — на экране подсетей
    "adm.gw.smb_ask", "adm.gw.smb_yes", "adm.gw.smb_ask.off", "adm.gw.smb_yes.off", "adm.gw.smb_ask.noresolver",
    "adm.gw.smb_ask.nofw", "adm.gw.smb_yes.records_failed",
    # «⬅️ Назад» и «⬅️ В меню» карточки по пути, которым пришли: в 5.0.0 панель снизу одна у всех путей, а пинг — значение
    # строки, его исход у резерва тот же, что у несущего
    "adm.link.gw.nav", "adm.link.gw.standby", "adm.link.gw.one", "adm.link.gw.ping", "adm.link.gw.label",
    "adm.link.gw.label_cancel", "adm.link.gw.new.back", "adm.gw.ping.standby",
    # набор кнопок резерва с VPN за шлюзом — строки adm.gw.card.lan и ряд adm.gw.card.standby, своих у него нет
    "adm.gw.card.standby.lan",
    # карточка устройства шлюза — экран устройств: шлюз в нём — дверью в карточку шлюза
    "adm.gw.dev",
}
SHOTS_ALONE = (
    _shot("adm.gw.card.missing", (press("gws:card:9:"),)),
    _shot("adm.link.gw.missing", (start("gw-9"),)),
    _shot("adm.link.gw.zero", (start("gw-0"),)),
    _shot("adm.link.gw.garbage", (start("gw-abc"),)),
    _shot("adm.link.gw.new.missing", (start("gw-9-n"),)),
    _shot("adm.link.gwcfg", (start("gwcfg-1"),)),
)
PAIRED: tuple[tuple[Shot, PairWorld], ...] = (
    (_shot("adm.gw.card", (press(CARD),)), joined()),
    (_shot("adm.gw.card.lan", (press(CARD),), title="карточка: VPN за шлюзом включён — «🛜 Настройка роутера»"),
     joined(transit=True)),
    (_shot("adm.gw.card.standby", (press("gws:card:2:"),)), joined(standby=True)),
    (_shot("adm.gw.card.label", (press(CARD),)), joined(label="дача")),
    (_shot("adm.gw.ping", (press("gws:ping:1:"),), (*HOME, press(CARD)), title="пинг — замер сейчас, карточка на месте"),
     joined()),
    (_shot("adm.link.gw", (start("gw-1"),)), joined()),
    (_shot("adm.link.gw.new", (start("gw-1-n"),), title="/start gw-1-n — карточка новым сообщением"), joined()),
)
OFFLINE = (_shot("adm.gw.card.nolink", (press(CARD),),
                 title="карточка: шлюз не на связи — нагрузки и здоровья не узнать, остальное со слов сервера"), joined())
SHOTS = SHOTS_ALONE + tuple(c[0] for c in PAIRED) + (OFFLINE[0],)


@pytest.mark.parametrize("shot", SHOTS_ALONE, ids=[s.id for s in SHOTS_ALONE])
async def test_a_gateway_that_is_not_there(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        await _alone(s.world)
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})


@pytest.mark.parametrize("case", PAIRED, ids=[c[0].id for c in PAIRED])
async def test_the_card_of_a_joined_gateway(case, tmp_path, monkeypatch, sockdir):
    shot, world = case
    two = 2 if "standby" in shot.id else 1
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, gateways=two,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})


async def test_the_card_of_a_gateway_out_of_touch(tmp_path, monkeypatch, sockdir):
    shot, world = OFFLINE
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, zone=shot.zone, nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
        block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
