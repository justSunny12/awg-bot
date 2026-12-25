"""server.py — слова «🖥 Сервер AWG»: то, что уходит в новые ссылки, и почему порт и подсеть сейчас не сменить."""
from __future__ import annotations

import ipaddress
from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

ADDRESS: Final = "🌐 Адрес"
NAME: Final = "🏷 Имя"
DNS: Final = "🔒 DNS"
MTU: Final = "📏 MTU"
KEEPALIVE: Final = "📡 Keepalive"
PORT: Final = "🚚 Порт и подсеть"
MODULE: Final = "🧩 Модуль AWG"
SET_UP: Final = "настроить"
CHANGE: Final = "сменить"
NO_ADDRESS: Final = "⚠️ не задан"
UNKNOWN: Final = "не определён"
UNREAD: Final = "не определены"
OWN: Final = "свой резолвер"
PUBLIC: Final = "публичный"
WILL_BE_OWN: Final = "публичный, при переезде станет свой"

ADDRESS_ASK: Final = "Адрес сервера"
NAME_ASK: Final = "Имя сервера"
DNS_ASK: Final = "DNS пользователей"
MTU_ASK: Final = "MTU"
ADDRESS_HINT: Final = "Пришли домен или IP — попадёт в новые ссылки"
NAME_HINT: Final = "Пришли имя — его видно пользователю в приложении"
DNS_HINT: Final = "Пришли один или два адреса через запятую"
LONG_ADDRESS: Final = "Адрес"             # переспрос о длине: чем названо введённое
LONG_NAME: Final = "Имя"
IP_TYPO: Final = "Похоже на IP с опечаткой — проверь числа"
NOT_HOST: Final = "Нужен IP или доменное имя"
DNS_COUNT: Final = "Нужен один или два адреса"

NOTE: Final = ("Правки уходят только в новые ссылки: старые несут то, с чем их выдали.\n"
               "Порт и подсеть меняются переездом: каждое устройство получит вторую конфигурацию, пользователи применят её, "
               "когда им будет удобно")


def address(host: str) -> str:
    """Простой текст значения: домен как есть, у IP — что домена нет."""
    if not host:
        return NO_ADDRESS
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host
    return f"{host} — IP, домена нет"


def keepalive(span: str) -> str:
    """Диапазон секунд из настройки: «25-35» → «25–35»."""
    return _e(span.replace("-", "–"))


def not_ip(word: str) -> str:
    return f"«{word}» — не IP-адрес"


def port(value: int | None, subnet: str) -> str:
    return f"{value}, {subnet}" if value else subnet


def module(version: str, generation: int) -> str:
    return " · ".join(filter(None, (_e(version) or UNKNOWN, f"поколение {generation}" if generation else "")))


def port_differs(declared: int, real: int) -> str:
    return rich.para(f"⚠️ В настройках бота порт {declared}, а интерфейс слушает {real}: ссылки идут с портом интерфейса, "
                     "проверки смотрят в настройки — поправь порт в них")


def blocked(reason: str) -> str:
    return rich.para(f"🚚 Сменить порт или подсеть сейчас нельзя: {_e(reason)}")


__all__ = ["ADDRESS", "ADDRESS_ASK", "ADDRESS_HINT", "CHANGE", "DNS", "DNS_ASK", "DNS_COUNT", "DNS_HINT", "IP_TYPO", "KEEPALIVE",
           "MODULE", "MTU", "MTU_ASK", "NAME", "NAME_ASK", "NAME_HINT", "NOTE", "NOT_HOST", "LONG_ADDRESS",
           "LONG_NAME", "OWN", "PORT", "PUBLIC", "SET_UP", "UNREAD", "WILL_BE_OWN", "address", "blocked", "keepalive", "module", "not_ip", "port", "port_differs"]
