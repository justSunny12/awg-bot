"""marks.py — путь к Telegram и GitHub (метки диапазонов в аплинк), подсети других шлюзов, маскарад к роутеру.

Диапазоны Telegram и GitHub — те же, что у скрипта обвязки (наборы `tg_nets4`, `gh_nets4` ставит он): агент их
сверяет и недостающее лечит перевыставлением, своих правил не пишет. Таблица — одно целое: пропали диапазоны —
значит пропала (или устарела) вся она.

Пояснения проверок (`Note`): `missing` с `number` — сколько диапазонов нет, с `names` — каких подсетей нет;
маскарад к роутеру — `unconfirmed`, `absent` (итога обвязки нет), `no_default_route`, `no_gateway`, `rule_extra`
(`names` — лишнее правило), `outside_lan` (`names` — роутер и, если есть, лишнее правило), `moved` (`names` — было,
стало), `no_rule` (`names` — роутер).
"""
from __future__ import annotations

import ipaddress
from typing import Final

from awgbot.agent.gw.host.model import Table
from awgbot.agent.gw.host.probe.reads import set_items, token
from awgbot.agent.gw.mon.model import Check, Note
from awgbot.core.link.model import GwEnv, GwState
from awgbot.core.route.model import DefaultRoute
from awgbot.proto.types import Net4

# Telegram — метка в аплинк: агент говорит с Bot API только через сервер. Список — как TG_NETS скрипта обвязки.
TG_RANGES: Final[tuple[Net4, ...]] = tuple(Net4(n) for n in (
    "91.108.4.0/22", "91.108.8.0/22", "91.108.12.0/22", "91.108.16.0/22", "91.108.20.0/22", "91.108.56.0/22",
    "149.154.160.0/20", "185.76.151.0/24"))
# GitHub той же меткой в аплинк: с него агент обновляется, а в юрисдикции шлюза он без туннеля недоступен.
GH_RANGES: Final[tuple[Net4, ...]] = tuple(Net4(n) for n in (
    "140.82.112.0/20", "143.55.64.0/20", "185.199.108.0/22", "192.30.252.0/22"))


def tg_missing(tab: Table | None) -> tuple[Net4, ...]:
    """Диапазоны Telegram, которых нет в наборе `tg_nets4`; таблицы нет — все."""
    have = set_items(tab, "tg_nets4")
    return tuple(n for n in TG_RANGES if n not in have)


def tg_check(tab: Table | None) -> Check:
    """Непрочитанная таблица судится как пропавшая: диапазонов не видно — значит, их нет все, и такт перевыставит
    обвязку тем же путём, что при неполной таблице. «Не узнать» здесь было бы хуже: без этого пути шлюз нем, а
    перевыставление идемпотентно и под общим окном, так что лечение вслепую ничего не ломает."""
    missing = tg_missing(tab)
    if not missing:
        return Check("tg_route", True)
    return Check("tg_route", False, heal=True, note=Note("missing", number=len(missing)))


def gh_check(tab: Table | None, unread: bool) -> Check:
    """Отдельно от Telegram: набор `gh_nets4` ставит скрипт обвязки — его копию кладёт обновление, а
    «🚑 Восстановить» прогоняет её (сам такт этого не лечит)."""
    if unread:
        return Check("gh_route", None, note=Note("unread"))
    have = set_items(tab, "gh_nets4")
    missing = [n for n in GH_RANGES if n not in have]
    if not missing:
        return Check("gh_route", True)
    return Check("gh_route", False, note=Note("missing", number=len(missing)))


def peer_nets_check(tab: Table | None, unread: bool, env: GwEnv | None) -> Check | None:
    """Подсети за другими шлюзами: набор `peer_nets4` против `PEER_LAN_NETS` юнита. Строки нет — проверки нет:
    функции на этом шлюзе нет."""
    want = tuple(env.peer_lan_nets or ()) if env is not None else ()
    if not want:
        return None
    if unread:
        return Check("peer_nets", None, note=Note("unread"))
    have = set_items(tab, "peer_nets4")
    missing = tuple(token(n) for n in want if n not in have)
    if not missing:
        return Check("peer_nets", True)
    return Check("peer_nets", False, note=Note("missing", names=missing))


def in_own_nets(addr: str, env: GwEnv | None) -> bool:
    """Адрес внутри одной из своих подсетей (`LAN_SUBNETS` юнита)."""
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return False
    for raw in (env.lan_subnets or ()) if env is not None else ():
        try:
            if ip in ipaddress.IPv4Network(str(raw), strict=False):
                return True
        except ValueError:
            continue
    return False


def router_check(tab: Table | None, st: GwState | None, env: GwEnv | None,
                 route: DefaultRoute | None) -> tuple[Check | None, bool]:
    """Маскарад соседей к роутеру (VPN-транзит и подсети других шлюзов): адрес в правиле таблицы против роутера
    сейчас — шлюза маршрута по умолчанию внутри своих подсетей, как его берёт скрипт. Разошлись (DHCP шлюза сменил
    адрес роутера, роутер ушёл из сети) — флаг такту: перевыставить обвязку, скрипт возьмёт адрес заново. Итога
    обвязки нет — тот же флаг: перевыставление запишет его заново. Шлюз слота не подтверждён или маршрута по
    умолчанию нет — «не проверено». Без VPN-транзита или соседей проверки нет. Группа `svc` — соседи — не авария
    обвязки. Ответ — (проверка или `None`, нужен ли перевыставление)."""
    if tab is None or env is None or not env.lan_mode or not env.peer_lan_nets:
        return None, False

    def check(ok: bool | None, note: Note | None, stale: bool = False) -> tuple[Check, bool]:
        return Check("router_masq", ok, group="svc", heal=stale, note=note), stale
    if st is not None and st.applied and st.mark in ("foreign", "unconfirmed"):
        return check(None, Note("unconfirmed"))
    if st is None:
        return check(None, Note("unread"))
    if not st.applied:
        return check(False, Note("absent"), True)
    if route is None:
        return check(None, Note("unread"))
    if not route.present:
        return check(None, Note("no_default_route"))
    have = sorted(str(a) for a in tab.router_masq)
    via = str(route.via or "")
    if not via:
        if have:
            return check(False, Note("rule_extra", names=(token(have[0]),)), True)
        return check(None, Note("no_gateway"))
    if not in_own_nets(via, env):
        if have:
            return check(False, Note("outside_lan", names=(token(via), token(have[0]))), True)
        return check(None, Note("outside_lan", names=(token(via),)))
    if have == [via]:
        return check(True, None)
    if have:
        return check(False, Note("moved", names=(token(have[0]), token(via))), True)
    return check(False, Note("no_rule", names=(token(via),)), True)


__all__ = ["GH_RANGES", "TG_RANGES", "gh_check", "in_own_nets", "peer_nets_check", "router_check", "tg_check",
           "tg_missing"]
