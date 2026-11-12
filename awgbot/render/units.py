"""units.py — числа в словах, общие у агента и бота: склонение по числу и
объём трафика с единицей («8,99 ГБ», «1,5 ТБ», «(↑ … | ↓ …)»).

Одна логика на весь проект: форматтеры экранов (`render/textfmt`, `render/timeutil`)
отдают эти же объекты или зовут их.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

# Дубль services.BYTES_PER_GB — НАМЕРЕННО: физическая константа (разойтись не
# может), а импорт services сюда тащил бы весь сервис-слой в текст-слой.
_BYTES_PER_GB = 1024 ** 3
_BYTES_PER_TB = 1024 ** 4


def plural_ru(n: int, one: str, few: str, many: str) -> str:
    """Русское склонение по числу: 1 устройство, 2 устройства, 5 устройств."""
    n_abs = abs(n)
    n100 = n_abs % 100
    n10 = n_abs % 10
    if 10 < n100 < 20:
        return many
    if n10 == 1:
        return one
    if 1 < n10 < 5:
        return few
    return many


def _num(value: int | float | str | None, unit_bytes: int) -> str:
    """Число в единицах unit_bytes: арифметическое округление до сотых (единица
    подбирается так, что сотые и есть две значащие цифры), хвостовые нули
    долой, дробная часть — через запятую, как в русском: «8,99», «50», «0,5»,
    «0»."""
    d = (Decimal(int(value or 0)) / Decimal(unit_bytes)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)
    s = f"{d:f}"
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return s.replace(".", ",")


def unit_for(*values: int) -> tuple[str, int]:
    """Единица по большему из значений: от терабайта — «ТБ», иначе «ГБ»; в
    паре «использовано из лимита» единица одна на оба числа."""
    if max((int(v or 0) for v in values), default=0) >= _BYTES_PER_TB:
        return "ТБ", _BYTES_PER_TB
    return "ГБ", _BYTES_PER_GB


def amount(num_bytes: int, unit_bytes: int) -> str:
    """Число в единице без подписи: ноль — «0», ненулевая мелочь — «0,01»."""
    n = int(num_bytes or 0)
    if 0 < n < unit_bytes // 100:
        return "0,01"
    return _num(n, unit_bytes)


def volume(num_bytes: int) -> str:
    """Объём с единицей: «0 ГБ», «0,01 ГБ», «8,99 ГБ», «1,5 ТБ»."""
    unit, ub = unit_for(num_bytes)
    return f"{amount(num_bytes, ub)} {unit}"


def _updown(rx: int, tx: int) -> str:
    return f"(↑ {volume(rx)} | ↓ {volume(tx)})"
