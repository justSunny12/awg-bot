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


def traffic_month(limit: int) -> str:
    """Предел трафика в сводке условий: «100 ГБ в месяц»; без предела — «∞ ГБ в месяц»."""
    return f"{volume(limit) if limit else '∞ ГБ'} в месяц"


def _updown(rx: int, tx: int) -> str:
    return f"(↑ {volume(rx)} | ↓ {volume(tx)})"


# Разряды — узким неразрывным пробелом (как `textfmt.base.num`): `textfmt` сам берёт объёмы отсюда, импорт
# обратно замкнул бы круг
_THIN = " "
_MIB = 1024 ** 2
DISK_INDENT = " " * 7           # строки носителей — под строкой «📈 …»: «диск» встаёт под «CPU» (подобрано по экрану)


def _frac2(value: float) -> str:
    """Две значащие цифры дроби, хвостовые нули долой: «1,68», «1,5», «2»."""
    s = f"{value:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def ram_pair(used: int, total: int) -> str:
    """«3 200/7 812 МБ» — занято/всего, всегда в МБ, единица только у последнего числа (смешение МБ и ГБ в одной
    паре читалось плохо). Аргументы — байты."""
    def mb(n: int) -> str:
        return f"{int(n) // _MIB:,}".replace(",", _THIN)
    return f"{mb(used)}/{mb(total)} МБ"


def _gb_size(gb: float) -> str:
    """Объём: ГБ — целыми, ТБ — с двумя значащими знаками (1024 ГБ = 1 ТБ)."""
    if gb >= 1024:
        return _frac2(round(gb / 1024, 2)) + " ТБ"
    return f"{round(gb)} ГБ"


def disk_pair(used: int, total: int) -> str:
    """«10/200 ГБ», «100 ГБ/1,68 ТБ», «1,2/1,68 ТБ» — занято/всего; аргументы — байты."""
    used_gb, total_gb = used / _BYTES_PER_GB, total / _BYTES_PER_GB
    if total_gb < 1024:
        return f"{round(used_gb)}/{round(total_gb)} ГБ"
    if used_gb < 1024:
        return f"{round(used_gb)} ГБ/{_gb_size(total_gb)}"
    return _frac2(round(used_gb / 1024, 2)) + f"/{_gb_size(total_gb)}"


def disk_lines(disks: list[tuple[int, int]]) -> list[str]:
    """Строки носителей для панели: один — «диск 10/200 ГБ»; несколько — по два в строку, с номерами: «диск 1 -
    10/200 ГБ · диск 2 - 100 ГБ/1,68 ТБ». `disks` — [(занято, всего)] в байтах."""
    pairs = [disk_pair(used, total) for used, total in disks]
    if not pairs:
        return []
    if len(pairs) == 1:
        return [f"{DISK_INDENT}диск {pairs[0]}"]
    items = [f"диск {i} - {p}" for i, p in enumerate(pairs, 1)]
    return [DISK_INDENT + " · ".join(items[i:i + 2]) for i in range(0, len(items), 2)]


def online_value(profiles: int, devices: int) -> str:
    """«2 профиля, 2 устройства» — значение счётчика «на связи»; на связи только устройства без профиля — одни
    устройства, «1 устройство» (нули не выводим); никого — «0»."""
    if not devices:
        return "0"
    shown = f"{devices} {plural_ru(devices, 'устройство', 'устройства', 'устройств')}"
    if not profiles:
        return shown
    return f"{profiles} {plural_ru(profiles, 'профиль', 'профиля', 'профилей')}, {shown}"
