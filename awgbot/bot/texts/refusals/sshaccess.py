"""sshaccess.py — слова отказов модуля порта входа: «🅿️ Порт» раздела «🛡 SSH-доступ».

Те же, что говорил прежний слой, когда отказ модуля проходил через его обёртку: этот порт уже
выбран, порт занят процессом, sshd новый порт не принял — его ответ как есть. Чужой владелец
конфига sshd словами не говорится: раздел отвечает на него экраном отказа (как прежде). Служба
хоста не ответила — общие слова (`common.CORE_DOWN`).
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

# как `refusals.Entry`: строка или слова от данных отказа (реестр импортирует этот файл сам)
Entry = Union[str, Callable[[Mapping[str, object]], str]]


def _same(data: Mapping[str, object]) -> str:
    return f"порт {data.get('port')} уже выбран текущий"


def _busy(data: Mapping[str, object]) -> str:
    return f"порт {data.get('port')} уже занят процессом {data.get('by')}"


def _sshd(data: Mapping[str, object]) -> str:
    """Ответ sshd или службы хоста; без него — код отказа, как у прежней обёртки."""
    return str(data.get("detail") or "failed")


WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    ("sshaccess.port_change", "same"): _same,
    ("sshaccess.port_change", "busy"): _busy,
    ("sshaccess.port_change", "sshd"): _sshd,
}

__all__ = ["WORDS"]
