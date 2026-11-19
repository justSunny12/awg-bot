"""_supply.py — что о AmneziaWG несёт своя поставка: манифест `install/awg.lock` рядом с кодом.

Поколение — класс совместимости протокола. Версия ядра прибита к поставке; пока поколение то же, модуль
подменяется на месте и никто ничего не замечает. Растёт поколение — новое ядро не обслужит пользователей
прежнего, и нужен переезд профилей. Идентификатор протокола уезжает в каждую выданную ссылку и заморожен на
поколение. Манифест — файл поставки `КЛЮЧ=значение` (его читает и установщик): нет файла или поля — поколением
поставка не управляет (`0`), идентификатора нет (пусто).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Final

log = logging.getLogger("awgbot.agent.migration")

LOCK_PATH: Final = Path(__file__).resolve().parents[3] / "install" / "awg.lock"   # корень поставки
_MAX: Final = 64 * 1024


@dataclass(frozen=True)
class Supply:
    generation: int                                   # 0 — не объявлено
    protocol_id: str                                  # пусто — не объявлено


def read(path: Path | None) -> Supply:
    """Манифест поставки; `None` — манифеста у сборки нет. Не читается — как без него, строкой журнала."""
    if path is None:
        return Supply(0, "")
    try:
        raw = path.read_bytes()[:_MAX].decode("utf-8", errors="replace")
    except FileNotFoundError:
        return Supply(0, "")
    except OSError as e:
        log.warning("переезд: манифест поставки %s не прочитан: %s", path, e)
        return Supply(0, "")
    values: dict[str, str] = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    gen = values.get("AWG_GENERATION", "")
    return Supply(int(gen) if gen.isascii() and gen.isdigit() else 0, values.get("AWG_PROTOCOL_ID", "")[:64])


__all__ = ["LOCK_PATH", "Supply", "read"]
