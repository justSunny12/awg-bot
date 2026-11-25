"""lead_needs.py — швы стороны лидера кворума: чтения, которые нужны снимку фактов `quorum_lead` и которых нет среди
соседей сборки `Quorum` — их исполняют другие части того же подпакета (ключ кворума, адресный план зондов) и модуль,
знающий имя сервера. Сторона лидера получает их именованными аргументами своей сборки.
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.reserve.quorum.model import QKeysInfo
from awgbot.proto.types import Net4


class QKeysRead(Protocol):
    """Ключ кворума без секретов (`Quorum.keys`): поколения, порог, держатели и их подтверждения; многочлена нет —
    `None`. Чтение памяти и своего ключа состояния: в транзакции перехода зовётся как есть."""

    def __call__(self) -> QKeysInfo | None: ...


class Overlaps(Protocol):
    """Подсети, которые пересекают блок зондов (пользователей, зоны, локальных сетей шлюзов), — причины `overlap`
    выключенного кворума; пересечений нет — пусто."""

    def __call__(self) -> tuple[Net4, ...]: ...


class ServerName(Protocol):
    """Имя своего сервера сейчас (его меняют на ходу) — полям событий; не названо — пусто. У сервера пары шов
    связывает общая сборка резерва с `configs.api.Api.server_name`."""

    def __call__(self) -> str: ...


__all__ = ["Overlaps", "QKeysRead", "ServerName"]
