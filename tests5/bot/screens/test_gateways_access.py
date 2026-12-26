"""«🛡 SSH-доступ» шлюза — эталоны на стенде двух ролей: шлюз подключён сопряжением, раздел читает и пишет его агент через
канал сервера. Фильтр выключен; включён с адресами (их внёс и фильтр включил администратор сервера, как из чата); конфиг
sshd ведёт OMV (модель хоста шлюза); шлюз не на связи; ввод адреса с отказом агента; ввод порта.

Цена ошибки: администратор видит вход снаружи закрытым, когда он открыт всем, или «изменить» у порта, который ведёт OMV;
шлюз без связи выглядит шлюзом без фильтра.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from awgbot.agent.firewall import api as firewall_api
from awgbot.core.host.model import Rivals
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as WA
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit.host_gw import GatewayHost
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, press, start, take, text
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

PairWorld = Callable[[Pair], Awaitable[None]]
SLOT = 1
OPEN = press(f"gws:ssh:{SLOT}:")
READY = (start(""),)
HERE = (*READY, OPEN)
IP1, IP2 = "203.0.113.5", "198.51.100.0/24"


def joined(allow: tuple[str, ...] = ()) -> PairWorld:
    """Шлюз пары подключён к серверу сопряжением; `allow` — администратор сервера внёс эти адреса в список входа шлюза и
    включил фильтр."""
    async def build(p: Pair) -> None:
        w = p.server.world
        # вторых владельцев правил на шлюзе нет: модель хоста шлюза этого вопроса не отвечает сама
        p.gateways[0].agent.host.answer_with("host.fw_rivals", lambda: Rivals(ufw=False, firewalld=False))
        await WA.base(w)
        await WA.routing(w)
        slot = await WP.join(p)
        if allow:
            await w.wire(w.admin, firewall_api.Api, "firewall", "allow_add", list(allow), to=slot)
            await w.wire(w.admin, firewall_api.Api, "firewall", "enable", to=slot)
        await W.seen(w, w.admin, "Admin")
    return build


def _shot(sid: str, title: str, steps: tuple, ready: tuple = READY) -> Shot:
    return Shot(sid, "admin", steps, None, title, me=ADMIN, ready=ready)


# раздел был у бота шлюза 4.2.0, у сервера его не было: всё — новое
ADDED = {"adm.gw.ssh", "adm.gw.ssh.on", "adm.gw.ssh.omv", "adm.gw.ssh.offline", "adm.gw.ssh.add", "adm.gw.ssh.add.bad",
         "adm.gw.ssh.port"}
# (снимок, мир, модель хоста шлюза, снимок — пока шлюз на связи)
CASES: tuple[tuple[Shot, PairWorld, GatewayHost | None, bool], ...] = (
    (_shot("adm.gw.ssh", "SSH-доступ шлюза: фильтр выключен — снаружи открыт всем", (OPEN,)), joined(), None, True),
    (_shot("adm.gw.ssh.on", "SSH-доступ шлюза: фильтр включён — только адреса списка", (OPEN,)), joined((IP1, IP2)), None,
     True),
    (_shot("adm.gw.ssh.omv", "SSH-доступ шлюза: sshd_config ведёт OMV — порт меняют там", (OPEN,)), joined(),
     GatewayHost(sshd_kind="omv"), True),
    (_shot("adm.gw.ssh.offline", "SSH-доступ шлюза: шлюз не на связи — одна строка, без кнопок", (OPEN,)), joined(), None,
     False),
    (_shot("adm.gw.ssh.add", "SSH-доступ шлюза: адреса — приглашение", (press(f"gws:address:{SLOT}:"),), HERE), joined(),
     None, True),
    (_shot("adm.gw.ssh.add.bad", "SSH-доступ шлюза: адрес — не адрес, ввод жив", (text("мусор"),),
           (*HERE, press(f"gws:address:{SLOT}:"))), joined(), None, True),
    (_shot("adm.gw.ssh.port", "SSH-доступ шлюза: порт — приглашение", (press(f"gws:port:{SLOT}:"),), HERE), joined(), None,
     True),
)
SHOTS = tuple(c[0] for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_ssh_access_of_a_gateway_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, world, host, online = case
    async with pair(tmp_path, monkeypatch, sockdir, server_host=WA.HOST, gateway=host, zone=shot.zone,
                    nets={"updates": Releases()}) as p:
        with p.sessions():
            await world(p)
            block = await take(shot, p.server) if online else ""
        if not online:
            block = await take(shot, p.server)
    catalog.check(shot.role, {shot.id: block})
