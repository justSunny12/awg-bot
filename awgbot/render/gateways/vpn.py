"""vpn.py — слова экрана «🔀 VPN за шлюзом»: режим, состояние по проверкам шлюза, общие списки, подробности, пояснение.

Режим знает сервер, прочее — шлюз: не ответил — сказано, что связи нет, а не «работает». Состояние «🟢» — только когда
шлюз ответил и проверки VPN за шлюзом прошли; не проверено — так и сказано.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final, Mapping

from awgbot.render.textfmt.base import _e, num
from awgbot.render.units import plural_ru

MODE: Final = "Режим"
ON: Final = "✅ вкл"
OFF: Final = "☑️ выкл"
TURN_ON: Final = "включить"
TURN_OFF: Final = "выключить"
NETS_FIRST: Final = "Сначала задай подсети в настройках шлюза"
OTHER_LINE: Final = "⚠️ Шлюз на другой версии — сначала обнови его"

STATE: Final = "Состояние"
WORKS: Final = "🟢 работает"
UNCHECKED: Final = "🟡 не проверено"          # проверки есть, а итога у них ещё нет
UNKNOWN: Final = "🟡 не узнать"               # проверки шлюза не прочитаны
# проверки VPN за шлюзом: код → имя (как их называл прежний выпуск)
CHECKS: Final[Mapping[str, str]] = {
    "lists_script": "скрипт списков", "transit": "VPN за шлюзом", "resolver": "резолвер",
    "upstream": "апстрим через аплинк", "lan_table": "таблица локальной сети", "lists": "списки",
    "lan_traffic": "трафик с роутера", "lan_dns": "DNS с роутера", "own_lists": "свои списки"}
OTHER_CHECK: Final = "другая проверка"

ROUTER: Final = "🛜 Роутер"
COMMANDS: Final = "команды"
SHARED: Final = "📋 Общие списки"
NEVER: Final = "ещё не обновлялись"
COUNTS_UNREAD: Final = "счёт не прочитан"

DETAILS: Final = "🔎 Подробности"
IFACE: Final = "Интерфейс"
FROM_ROUTER: Final = "С роутера"
IN_TUNNEL: Final = "В туннеле"
DNS: Final = "DNS"
SMB: Final = "🗂 SMB"
NOT_KNOWN: Final = "не узнать"
NO_ADDRS: Final = "адресов нет"
UPLINK: Final = "аплинк"
SMB_NONE: Final = "не найдены"
SMB_WAIT: Final = "обновляю…"

NOTE: Final = ("Роутер отправляет трафик локальной сети на шлюз; шлюз пускает домены и подсети из списков в туннель "
               "(через сервер AWG), остальное — напрямую (через провайдера).",
               "Домен действует и на поддомены; есть в обоих списках — побеждает «напрямую».")
NOTE_SHARED: Final = "Свои списки общие для всех шлюзов: правка уходит остальным сразу, а кто не на связи — при подключении"


def broken(codes: Iterable[str]) -> str:
    """Что не так: имена проверок, не прошедших, по разу."""
    return "🔴 " + ", ".join(dict.fromkeys(CHECKS.get(c, OTHER_CHECK) for c in codes))


def code(value: object | None) -> str:
    return NOT_KNOWN if value is None else f"<code>{_e(value)}</code>"


def shared(domains: int | None, nets: int | None, when: str) -> str:
    """Общие списки: сколько доменов и подсетей, когда обновлены (`when` — разметка момента; пусто — не обновлялись)."""
    counts = COUNTS_UNREAD if domains is None or nets is None else (
        f"{num(domains)} {plural_ru(domains, 'домен', 'домена', 'доменов')}, "
        f"{num(nets)} {plural_ru(nets, 'подсеть', 'подсети', 'подсетей')}")
    return f"{counts} · {when or NEVER}"


def iface(name: str | None, addr: str | None) -> str:
    return f"{code(name)} · {code(addr)}"


def packets(n: int | None) -> str:
    return NOT_KNOWN if n is None else f"{num(n)} {plural_ru(n, 'пакет', 'пакета', 'пакетов')}"


def dns(resolver: str | None, uplink: str | None) -> str:
    return f"{code(resolver)} через {code(uplink) if uplink else UPLINK}"


def virtual(nets: Sequence[str], more: str) -> str:
    """Адреса в туннеле; `more` — дверь к остальным, когда названа только первая."""
    if not nets:
        return NO_ADDRS
    shown = nets[:1] if more else nets
    return ", ".join(code(n) for n in shown) + (f" {more}" if more else "")


def rest(n: int) -> str:
    return f"и ещё {n}"


def smb(own: int, peer: int, waiting: bool) -> str:
    if waiting:
        return SMB_WAIT
    return f"свои — {own}, внешние — {peer}" if own or peer else SMB_NONE


def note(shared_on: bool) -> tuple[str, ...]:
    return (*NOTE, NOTE_SHARED) if shared_on else NOTE


__all__ = ["CHECKS", "COMMANDS", "COUNTS_UNREAD", "DETAILS", "DNS", "FROM_ROUTER", "IFACE", "IN_TUNNEL", "MODE", "NETS_FIRST",
           "NEVER", "NOTE", "NOTE_SHARED", "NOT_KNOWN", "NO_ADDRS", "OFF", "ON", "OTHER_CHECK", "OTHER_LINE", "ROUTER",
           "SHARED", "SMB", "SMB_NONE", "SMB_WAIT", "STATE", "TURN_OFF", "TURN_ON", "UNCHECKED", "UNKNOWN", "UPLINK",
           "WORKS", "broken", "code", "dns", "iface", "note", "packets", "rest", "shared", "smb", "virtual"]
