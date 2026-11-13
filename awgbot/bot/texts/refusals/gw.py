"""gw.py — слова отказов договора шлюза: «🛡 SSH-доступ» бота шлюза (порт, адреса, фильтр снаружи).

Те же, что говорил прежний слой шлюза, когда отказ модуля проходил через его обёртку: не порт,
sshd не запущен, этот порт уже выбран, порт занят процессом, таблица не перевыставлена, обвязка
перевыставляется дольше обычного, обвязка старого образца, не адрес, IPv6 (адрес моноширинным —
слова размечены), пустой ввод; ответ sshd, службы хоста или таблицы — как есть. Чужой владелец
конфига sshd словами не говорится: раздел отвечает на него экраном отказа (как прежде).
"""
from __future__ import annotations

import html
from typing import Callable, Final, Mapping, Union

# как `refusals.Entry`: строка или слова от данных отказа (реестр импортирует этот файл сам)
Entry = Union[str, Callable[[Mapping[str, object]], str]]

BAD_PORT: Final = "порт — число от 1 до 65535"
SSHD_DOWN: Final = "sshd не запущен — менять порт нечему"
OLD_PLUMBING: Final = "Обвязка шлюза старого образца — «🚑 Восстановить»"
EMPTY: Final = "пусто: жду адрес, подсеть или имя"


def _detail(data: Mapping[str, object]) -> str:
    """Ответ sshd, службы хоста или таблицы — как есть."""
    return str(data.get("detail") or "")


def _same(data: Mapping[str, object]) -> str:
    return f"порт {data.get('port')} уже выбран текущий"


def _busy(data: Mapping[str, object]) -> str:
    return f"порт {data.get('port')} уже занят процессом {data.get('by')}"


def _reassert(data: Mapping[str, object]) -> str:
    return f"таблица не перевыставлена: {data.get('detail')}"


def _timeout(data: Mapping[str, object]) -> str:
    return ("обвязка перевыставляется дольше обычного — фильтр " + ("включится" if data.get("on") else "выключится")
            + ", когда она доработает; проверь 🩺 Здоровье через минуту")


def _not_address(data: Mapping[str, object]) -> str:
    return f"«{data.get('token')}» не адрес, не подсеть и не имя"


def _ipv6(data: Mapping[str, object]) -> str:
    return f"<code>{html.escape(str(data.get('token') or ''), quote=False)}</code> — IPv6, а фильтр на шлюзе только IPv4"


WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    ("gw.ssh_port_busy", "bad_port"): BAD_PORT,
    ("gw.ssh_port_busy", "sshd"): _detail,
    ("gw.ssh_port_change", "bad_port"): BAD_PORT,
    ("gw.ssh_port_change", "sshd"): _detail,
    ("gw.ssh_port_change", "sshd_down"): SSHD_DOWN,
    ("gw.ssh_port_change", "same"): _same,
    ("gw.ssh_port_change", "busy"): _busy,
    ("gw.ssh_port_change", "reassert"): _reassert,
    ("gw.ssh_allow_add", "not_address"): _not_address,
    ("gw.ssh_allow_add", "ipv6"): _ipv6,
    ("gw.ssh_allow_add", "empty"): EMPTY,
    ("gw.ssh_filter_put", "guard"): _detail,
    ("gw.ssh_filter_put", "old_plumbing"): OLD_PLUMBING,
    ("gw.ssh_filter_put", "reassert"): _reassert,
    ("gw.ssh_filter_put", "timeout"): _timeout,
}

# слова уже размечены (адрес моноширинным, экранирован): показ не экранирует их второй раз
MARKUP: Final = frozenset({("gw.ssh_allow_add", "ipv6")})

__all__ = ["MARKUP", "WORDS"]
