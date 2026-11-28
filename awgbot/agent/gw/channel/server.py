"""server.py — что сервер сказал о себе (`role`), линия выпусков второй стороны, адрес сервера в линке.

`role` — данные с чужой машины, только для показа и правил шлюза: форму полей проверил словарь (`kinds.parse`), здесь
— ещё раз потолки, на которые опирается показ: версия — только X.Y.Z[.P] (иначе «не говорил»), адреса своей сети в
туннеле — не больше 64 сетей /16–/30 (что-то не так — поле целиком пусто: половину чужого списка показывать незачем),
бот сервера — короткое имя и подпись первого адаптера (адаптеров нет — бота сервер не поднял).

Линия: первое слово сервера формы 5.x другой линии (`need_release` либо `role`/`join_eph` с чужой линией) — кому
обновляться, решает сравнение линий: линия сервера новее — этому шлюзу до выпуска сервера (`need_here`), иначе —
серверу до линии шлюза.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Final, Mapping, cast

from awgbot.agent.gw.channel.model import Role, Server, Version
from awgbot.agent.wire.gwchan.kinds import First, Json
from awgbot.agent.wire.gwchan.link import link_hosts
from awgbot.agent.wire.gwchan.wgconf import split_list
from awgbot.proto import release as own_release
from awgbot.proto.types import Net4

VERSION_MAX: Final = 24
NETS_MAX: Final = 64
SLOT_NAME_MAX: Final = 64
BOT_MAX: Final = 32
BOT_NAME_MAX: Final = 64
_VER: Final = re.compile(r"[0-9]{1,4}(\.[0-9]{1,4}){2,3}")


def ver(text: str) -> tuple[int, ...]:
    """Выпуск или линия числами для сравнения; не по форме — пусто (меньше любого)."""
    return tuple(int(x) for x in text.split(".")) if _VER.fullmatch(text) else ()


def version_of(raw: Json) -> str | None:
    """Версия сервера — только X.Y.Z[.P] в пределе длины; иначе — «не говорил»."""
    if not isinstance(raw, str) or len(raw) > VERSION_MAX or _VER.fullmatch(raw) is None:
        return None
    return raw


def nets_of(raw: Json) -> list[str]:
    """Адреса своей сети в туннеле: список не длиннее 64, каждая запись — сеть /16–/30 без битов хоста; иначе пусто."""
    if not isinstance(raw, list) or len(raw) > NETS_MAX:
        return []
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            return []
        try:
            net = ipaddress.IPv4Network(item)
        except ValueError:
            return []
        if not 16 <= net.prefixlen <= 30:
            return []
        if str(net) not in out:
            out.append(str(net))
    return out


def facts(body: Mapping[str, Json]) -> dict[str, Json]:
    """Тело принятого `role` (после `kinds.parse`) → то, что хранится между сессиями."""
    ads = body.get("adapters")
    first = ads[0] if isinstance(ads, list) and ads and isinstance(ads[0], dict) else {}
    handle, name = first.get("handle"), first.get("name")
    standby = body.get("standby")
    label = body.get("name")
    return {"role": "active" if body.get("active") is True else "standby",
            "standby": standby if isinstance(standby, bool) else None,
            "slot_name": label[:SLOT_NAME_MAX] if isinstance(label, str) else "",
            "version": version_of(body.get("server")),
            "bot": handle[:BOT_MAX] if isinstance(handle, str) else "",
            "bot_name": name[:BOT_NAME_MAX] if isinstance(name, str) else "",
            "lan_virtual": list[Json](nets_of(body.get("lan_virtual")))}


def of(stored: Mapping[str, Json], carries: bool) -> Server:
    """Хранимое → тип договора. Сессии не было — роль `None`, прочее пусто."""
    role = stored.get("role")
    standby = stored.get("standby")
    slot_name, bot, bot_name = stored.get("slot_name"), stored.get("bot"), stored.get("bot_name")
    version = version_of(stored.get("version"))
    return Server(role=cast(Role, role) if role in ("active", "standby") else None,
                  carries=bool(carries and role == "active"),
                  standby=standby if isinstance(standby, bool) else None,
                  slot_name=slot_name[:SLOT_NAME_MAX] if isinstance(slot_name, str) else "",
                  version=Version(version) if version is not None else None,
                  bot=bot[:BOT_MAX] if isinstance(bot, str) else "",
                  bot_name=bot_name[:BOT_NAME_MAX] if isinstance(bot_name, str) else "",
                  lan_virtual=tuple(Net4(n) for n in nets_of(stored.get("lan_virtual"))))


def need_of(first: First, need_field: str) -> tuple[str, bool]:
    """Какой выпуск нужен и кому обновляться. `need_field` — выпуск сервера из его слова (`need` у `need_release`,
    `server` у прочих первых слов). Линия сервера новее своей — этому шлюзу до выпуска сервера; иначе серверу — до
    линии шлюза."""
    if ver(first.line) > ver(own_release.LINE):
        return need_field[:VERSION_MAX], True
    return own_release.LINE, False


def server_addr(own: str | None) -> str:
    """Адрес сервера — второй хост /30 своего адреса линка (`gw.host.link().addr`); адреса нет или сеть не /30 —
    пусто."""
    if not own:
        return ""
    try:
        iface = ipaddress.ip_interface(own)
    except ValueError:
        return ""
    if iface.version != 4 or iface.network.prefixlen != 30:
        return ""
    srv, gw = link_hosts(str(iface.network))
    return gw if str(iface.ip) == srv else srv


def conf_server_addr(address: str) -> str:
    """Адрес сервера по строке `[Interface] Address` конфига линка: первая запись IPv4 /30 списка; такой записи нет —
    пусто."""
    for item in split_list(address):
        got = server_addr(item)
        if got:
            return got
    return ""


__all__ = ["conf_server_addr", "facts", "need_of", "nets_of", "of", "server_addr", "ver", "version_of"]
