"""_supply.py — поколение AmneziaWG своей поставки: манифест `install/awg.lock` рядом с кодом (`КЛЮЧ=значение`,
его читает и установщик). Нет файла или поля — поколением поставка не управляет (`0`). Нужно и серверу (что
установлено — метке копии и стороне шлюза), и шлюзу (ступень другого поколения шлюзу не ставится), а модуля
переезда у шлюза нет — поэтому чтение своё."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Final

log = logging.getLogger("awgbot.agent.updates")

LOCK_PATH: Final = Path(__file__).resolve().parents[3] / "install" / "awg.lock"   # корень поставки
_MAX: Final = 64 * 1024


def generation(path: Path | None) -> int:
    if path is None:
        return 0
    try:
        raw = path.read_bytes()[:_MAX].decode("utf-8", errors="replace")
    except FileNotFoundError:
        return 0
    except OSError as e:
        log.warning("обновления: манифест поставки %s не прочитан: %s", path, e)
        return 0
    for line in raw.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == "AWG_GENERATION":
            value = value.strip().strip("\"'")
            return int(value) if value.isascii() and value.isdigit() else 0
    return 0


__all__ = ["LOCK_PATH", "generation"]
