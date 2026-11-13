"""slots.py — слова отказов модуля слотов шлюзов: подпись, предпочтительный слот, «SMB в туннеле»,
локальные подсети и VPN-транзит, снятие слота, смена ключей линка, токен бота шлюза.

Те же, что говорил прежний слой: слота нет — «Такого шлюза нет»; тумблер «SMB в туннеле» не
включить — слова того, что мешает (свой резолвер пользователей, резолвер администратора, фильтр
снаружи), не записан в настройки — слова хранилища; их агент отдаёт в `data.detail` отказа, и экран
ставит их в строку «⚠️ SMB в туннеле не переключён: …», как прежде текст исключения. Те же слова
«что мешает» всплывашка диалога тумблера показывает до диалога — по коду из чтения `slots.smb_tunnel`.

Подсети: причина отказа каждой подсети — по коду и полям (`lan_why`), отказ «ни одной годной» — из
первых отказов; VPN-транзит — по коду. Слова скрипта линка и обвязки (смена ключей, перекладка
трафика при снятии) и отказ токена агент отдаёт в `data.detail` — они идут как есть, кроме «нужен
шлюз новее» (код `old_agent`), у которого слова свои. Подключение шлюза командой (номер следующего
слота, команда, код, токен бота до кода) — так же словами тела в `data.detail`.
"""
from __future__ import annotations

import ipaddress
from typing import Any, Callable, Final, Mapping, Union

from awgbot.agent.slots.acts.model import LAN_SUBNETS_MAX

GONE: Final = "Такого шлюза нет"

# что мешает включить «SMB в туннеле» — по коду договора
SMB_BLOCKED: Final[Mapping[str, str]] = {
    "resolver": "Нужен свой резолвер: ⚙️ → 🖥 Сервер AWG → «🔒 Свой резолвер»",
    "admin_dns": "Резолвер администратора не поднят — на сервере: awg-bot resolver admin status",
    "filter": ("Нужен фильтр снаружи: ⚙️ → 🛡 SSH-доступ → «☑️ Фильтр снаружи» — без него имена увидят все "
               "пользователи"),
}


# VPN-транзит и подсети
LAN_NEEDED_OFF: Final = "включён VPN-транзит: сначала выключи его, потом убирай подсети"
LAN_NEEDED_ON: Final = "сначала задай локальную подсеть шлюза: по ней шлюз находит свой адрес"
NO_DEVICE: Final = "у слота нет устройства — без аплинка VPN-транзит не работает"
OLD_AGENT: Final = "Нужен агент шлюза v3.3.0"

_LAN_WHY: Final[Mapping[str, str]] = {
    "many": f"у шлюза не больше {LAN_SUBNETS_MAX} подсетей",
    "format": "не похоже на подсеть",
    "ipv6": "только IPv4",
    "public": "нужна частная подсеть: 10.0.0.0/8, 172.16.0.0/12 или 192.168.0.0/16",
    "wide": "шире /16: в туннеле на шлюз приходится /16, сузь подсеть",
    "host": "это один адрес, а нужна подсеть",
    "overlap": "пересекается с другой подсетью в списке",
    "users": "это подсеть профилей VPN",
    "link": "это подсеть линка",
}


def _field(r: Any, name: str) -> str:
    """Поле отказа подсети: вида договора (`LanRefused`) или словаря из данных отказа."""
    got = r.get(name) if isinstance(r, Mapping) else getattr(r, name, "")
    return str(got or "")


def lan_why(r: Any) -> str:
    """Почему подсеть не взята — словами прежнего разбора."""
    why = _field(r, "why")
    if why == "reserved":
        return f"в служебном пространстве сервера AWG ({_field(r, 'other')}): выбери другую подсеть"
    if why == "twin":
        a, b = ipaddress.ip_network(_field(r, "twin")), ipaddress.ip_network(_field(r, "other_twin"))
        if a == b:
            how = f"у обеих {a}"
        elif a.subnet_of(b):
            how = f"{a} внутри {b}"
        else:
            how = f"{b} внутри {a}"
        return (f"в туннеле пересеклась бы с {_field(r, 'other')} ({how}): адреса в туннеле подсетей одного "
                "шлюза не должны пересекаться")
    return _LAN_WHY.get(why, why)


def _none_kept(data: Mapping[str, object]) -> str:
    refused = data.get("refused")
    items = [r for r in refused if isinstance(r, Mapping)] if isinstance(refused, list) else []
    return "не принято: " + "; ".join(f"{_field(r, 'entry')[:40]} — {lan_why(r)}" for r in items)


def _detail(data: Mapping[str, object]) -> str:
    return str(data.get("detail") or "")


_smb = _detail

Entry = Union[str, Callable[[Mapping[str, object]], str]]

WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    ("slots.label", "no_slot"): GONE,
    ("slots.prefer", "no_slot"): GONE,
    ("slots.smb_tunnel_put", "smb"): _smb,
    ("slots.lan_nets", "no_slot"): GONE,
    ("slots.lan_nets", "lan_needed"): LAN_NEEDED_OFF,
    ("slots.lan_nets", "lan_refused"): _none_kept,
    ("slots.lan_mode", "no_slot"): GONE,
    ("slots.lan_mode", "lan_needed"): LAN_NEEDED_ON,
    ("slots.lan_mode", "no_device"): NO_DEVICE,
    ("slots.ping", "no_slot"): GONE,
    ("slots.remove", "switch"): _detail,
    ("slots.rekey", "no_slot"): GONE,
    ("slots.rekey", "old_agent"): OLD_AGENT,
    ("slots.rekey", "rekey_active"): _detail,
    ("slots.rekey", "fleet"): _detail,
    ("slots.rekey", "joining"): _detail,
    ("slots.rekey", "link"): _detail,
    ("slots.bot_put", "no_slot"): GONE,
    ("slots.bot_put", "bot"): _detail,
    ("slots.bot_off", "no_slot"): GONE,
    # подключение шлюза командой: слова тела — в `data.detail` (у «нет такого слота» без слов — свои)
    ("slots.join_peek", "fleet"): _detail,
    ("slots.join_peek", "limit"): _detail,
    ("slots.join_peek", "link"): _detail,
    ("slots.join_issue", "no_admin"): _detail,
    ("slots.join_issue", "no_slot"): GONE,
    ("slots.join_issue", "limit"): _detail,
    ("slots.join_issue", "device"): _detail,
    ("slots.join_issue", "fleet"): _detail,
    ("slots.join_issue", "link"): _detail,
    ("slots.join_code", "link"): _detail,
    ("slots.join_bot_put", "bot"): _detail,
}

# «нет порта или подсети линка» — слова с разметкой (имена настроек моноширинным); прочие слова причины
# «слотов больше не завести» разметки не несут и показываются так же
MARKUP: Final = frozenset({("slots.join_peek", "limit"), ("slots.join_issue", "limit")})
