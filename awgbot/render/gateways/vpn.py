"""vpn.py — слова экрана «🔀 VPN за шлюзом»: режим, состояние по проверкам шлюза, общие списки, подробности, пояснение.

Режим знает сервер, прочее — шлюз: не ответил — сказано, что связи нет, а не «работает». Состояние «🟢» — только когда
шлюз ответил и проверки VPN за шлюзом прошли; не проверено — так и сказано.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

from awgbot.render.gateways import checks
from awgbot.render.gateways.terms import NETS_FIRST, NEVER, SMB, TURN_OFF, TURN_ON
from awgbot.render.textfmt.base import _e, num
from awgbot.render.units import plural_ru

MODE: Final = "Режим"
ON: Final = "✅ вкл"
OFF: Final = "☑️ выкл"

STATE: Final = "Состояние"
WORKS: Final = "🟢 работает"
UNCHECKED: Final = "🟡 не проверено"          # проверки есть, а итога у них ещё нет
UNKNOWN: Final = "🟡 не узнать"               # проверки шлюза не прочитаны

ROUTER: Final = "🛜 Роутер"
COMMANDS: Final = "команды"
SHARED: Final = "📋 Общие списки"
COUNTS_UNREAD: Final = "счёт не прочитан"

DETAILS: Final = "🔎 Подробности"
IFACE: Final = "Интерфейс"
FROM_ROUTER: Final = "С роутера"
IN_TUNNEL: Final = "В туннеле"
DNS: Final = "DNS"
NOT_KNOWN: Final = "не узнать"
NO_ADDRS: Final = "адресов нет"
UPLINK: Final = "аплинк"
SMB_NONE: Final = "не найдены"
SMB_WAIT: Final = "обновляю…"
SMB_TUNNEL: Final = "SMB в туннеле"          # видны ли серверы SMB устройствам администратора через VPN
# что мешает (коды `slots.model.SmbBlock`): имена не отдаются, пока это не поправить
SMB_BLOCKED: Final = {
    "filter": "не видны: включи «🛡 Фильтр снаружи» в ⚙️ Настройки → 🛡 SSH-доступ",
    "admin_dns": "не видны: резолвер администратора не поставлен — обнови сервер AWG или запусти установщик ещё раз",
    "resolver": "не видны: нет своего резолвера — разверни РФ-доступ",
}

NOTE: Final = ("Роутер отправляет трафик локальной сети на шлюз; шлюз пускает домены и подсети из списков в туннель "
               "(через сервер AWG), остальное — напрямую (через провайдера).",
               "Домен действует и на поддомены; есть в обоих списках — побеждает «напрямую».")
NOTE_SHARED: Final = "Свои домены общие для всех шлюзов: правка уходит остальным сразу, а кто не на связи — при подключении"


def broken(codes: Iterable[str]) -> str:
    """Что не так: имена проверок, не прошедших, по разу."""
    return "🔴 " + ", ".join(dict.fromkeys(checks.name(c) for c in codes))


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


def smb_blocked(code: str) -> str:
    """Почему имена SMB не видны через VPN; не мешает ничего или причина незнакома — пусто."""
    return SMB_BLOCKED.get(code, "")


def note(shared_on: bool) -> tuple[str, ...]:
    return (*NOTE, NOTE_SHARED) if shared_on else NOTE


__all__ = ["COMMANDS", "COUNTS_UNREAD", "DETAILS", "DNS", "FROM_ROUTER", "IFACE", "IN_TUNNEL", "MODE", "NETS_FIRST",
           "NEVER", "NOTE", "NOTE_SHARED", "NOT_KNOWN", "NO_ADDRS", "OFF", "ON", "ROUTER",
           "SHARED", "SMB", "SMB_BLOCKED", "SMB_NONE", "SMB_TUNNEL", "SMB_WAIT", "STATE", "TURN_OFF", "TURN_ON", "UNCHECKED", "UNKNOWN", "UPLINK",
           "WORKS", "broken", "code", "dns", "iface", "note", "packets", "rest", "shared", "smb", "smb_blocked", "virtual"]
