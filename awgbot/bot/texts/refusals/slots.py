"""slots.py — слова отказов модуля слотов шлюзов: подпись, предпочтительный слот, «SMB в туннеле».

Те же, что говорил прежний слой: слота нет — «Такого шлюза нет»; тумблер «SMB в туннеле» не
включить — слова того, что мешает (свой резолвер пользователей, резолвер администратора, фильтр
снаружи), не записан в настройки — слова хранилища; их агент отдаёт в `data.detail` отказа, и экран
ставит их в строку «⚠️ SMB в туннеле не переключён: …», как прежде текст исключения. Те же слова
«что мешает» всплывашка диалога тумблера показывает до диалога — по коду из чтения `slots.smb_tunnel`.
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

GONE: Final = "Такого шлюза нет"

# что мешает включить «SMB в туннеле» — по коду договора
SMB_BLOCKED: Final[Mapping[str, str]] = {
    "resolver": "Нужен свой резолвер: ⚙️ → 🖥 Сервер AWG → «🔒 Свой резолвер»",
    "admin_dns": "Резолвер администратора не поднят — на сервере: awg-bot resolver admin status",
    "filter": ("Нужен фильтр снаружи: ⚙️ → 🛡 SSH-доступ → «☑️ Фильтр снаружи» — без него имена увидят все "
               "пользователи"),
}


def _smb(data: Mapping[str, object]) -> str:
    return str(data.get("detail") or "")


Entry = Union[str, Callable[[Mapping[str, object]], str]]

WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    ("slots.label", "no_slot"): GONE,
    ("slots.prefer", "no_slot"): GONE,
    ("slots.smb_tunnel_put", "smb"): _smb,
}
