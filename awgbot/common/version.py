"""version.py — что несёт поставка: номер версии и манифест AmneziaWG.

Единственный вход к корневому `awgbot/__version__.py`: его построчно читают
скрипты выпуска, поэтому он остаётся в корне пакета, а части берут номер
отсюда.

Манифест `install/awg.lock` рядом с кодом — файл поставки `КЛЮЧ=значение` (его
читает и установщик). Поколение — класс совместимости протокола: версия ядра
прибита к поставке, и пока поколение то же, модуль подменяется на месте; растёт
поколение — новое ядро не обслужит пользователей прежнего, нужен переезд
профилей. Идентификатор протокола уезжает в каждую выданную ссылку и заморожен на
поколение. Нет файла или поля — поколением поставка не управляет (`0`),
идентификатора нет (пусто). Читают его и переезд профилей, и обновления (выпуск
поколения ниже своего не ставится: откат кода ядро не возвращает) — поэтому
чтение одно, здесь.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

log = logging.getLogger("awgbot.supply")

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$")

AWG_LOCK: Final = Path(__file__).resolve().parents[2] / "install" / "awg.lock"   # манифест в корне поставки
_LOCK_MAX: Final = 64 * 1024


@dataclass(frozen=True)
class Supply:
    generation: int                                   # 0 — не объявлено
    protocol_id: str                                  # пусто — не объявлено


def supply(path: Path | None) -> Supply:
    """Манифест AmneziaWG поставки; `None` — манифеста у сборки нет. Не читается — как без него, строкой
    журнала."""
    if path is None:
        return Supply(0, "")
    try:
        raw = path.read_bytes()[:_LOCK_MAX].decode("utf-8", errors="replace")
    except FileNotFoundError:
        return Supply(0, "")
    except OSError as e:
        log.warning("манифест поставки %s не прочитан: %s", path, e)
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


def current() -> str:
    """Версия поставки, как в теге выпуска без ведущего «v»."""
    from awgbot import __version__ as root
    return str(root.__version__)


def parse(tag: str) -> tuple[int, ...] | None:
    """'v1.2.0'|'1.2.0' → (1,2,0); 'v1.2.0.3' → (1,2,0,3); иначе None.

    Четвёртая цифра — хотфикс поверх выпущенной версии. Кортежи разной длины
    Python сравнивает как надо: (1,2,0) < (1,2,0,3) < (1,2,1), — дополнять
    нулём нельзя, иначе 1.2.0 и 1.2.0.0 стали бы одним и тем же, и бот на
    хотфиксе считал бы себя базовой версией.
    """
    m = _SEMVER_RE.match(tag.strip())
    if not m:
        return None
    head = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return head + (int(m.group(4)),) if m.group(4) else head


def numbers(text: object) -> tuple[int, ...]:
    """Выпуск или линия числами для сравнения — по `parse`; не по форме (не строка, не `[v]X.Y.Z[.P]`, цифры не
    ASCII, число длиннее предела `int`) — пусто: меньше любого выпуска, равно только другому «не по форме».
    Через неё сравнивают выпуски и линии обе стороны канала шлюза, вход шлюза и его обновление: разбор,
    расходящийся на краях, дал бы двум концам канала разные ответы «кто новее»."""
    if not isinstance(text, str) or not text.isascii():
        return ()
    try:
        return parse(text) or ()
    except ValueError:
        return ()
