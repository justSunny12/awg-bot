"""units.py — числа в словах, общие у агента и бота: склонение по числу и
объём с единицей («548 МБ», «8,99 ГБ», «1,5 ТБ») и его разбивка «(↑1,2 ↓7,7)».

Одна логика на весь проект: форматтеры экранов (`render/textfmt`, `render/timeutil`)
отдают эти же объекты или зовут их.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

_MIB = 1024 ** 2
GIB = 1024 ** 3
_TIB = 1024 ** 4
_MIB_TOP = 1025 * _MIB          # меньше — в мегабайтах: «1 024 МБ», а не «1 ГБ»
# Разряды — узким неразрывным пробелом (как `textfmt.base.num`): `textfmt` сам берёт объёмы отсюда, импорт
# обратно замкнул бы круг
_THIN = "\u202f"

Split = tuple[int, int]         # объём частями, байт: ↑ — от устройств, ↓ — к ним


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
    """Единица по большему из значений: меньше 1025 МБ — «МБ», до терабайта — «ГБ», дальше — «ТБ»; в паре
    «использовано из лимита» единица одна на оба числа. Одни нули величины не имеют — «ГБ»."""
    top = max((int(v or 0) for v in values), default=0)
    if top >= _TIB:
        return "ТБ", _TIB
    if 0 < top < _MIB_TOP:
        return "МБ", _MIB
    return "ГБ", GIB


def amount(num_bytes: int, unit_bytes: int) -> str:
    """Число в единице без подписи. Мегабайты — целыми, разряды узким пробелом; остальное — до сотых. Ноль — «0»,
    ненулевая мелочь нулём не показывается: «1» в мегабайтах, «0,01» в остальных."""
    n = int(num_bytes or 0)
    if unit_bytes == _MIB:
        whole = int((Decimal(n) / _MIB).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        return f"{max(whole, 1 if n > 0 else 0):,}".replace(",", _THIN)
    if 0 < n < unit_bytes // 100:
        return "0,01"
    return _num(n, unit_bytes)


def volume(num_bytes: int) -> str:
    """Объём с единицей: «0 ГБ», «548 МБ», «8,99 ГБ», «1,5 ТБ»."""
    unit, ub = unit_for(num_bytes)
    return f"{amount(num_bytes, ub)} {unit}"


def updown(split: Split | None, unit_bytes: int) -> str:
    """« (↑1,2 ↓7,7)» — разбивка вслед за объёмом, в его единице: своей подписи у неё нет, иначе числа в скобках читались
    бы в другой. Разбивки нет или объём нулевой — пусто: «0 ГБ (↑0 ↓0)» ничего не говорит."""
    if split is None or not any(split):
        return ""
    up, down = split
    return f" (↑{amount(up, unit_bytes)} ↓{amount(down, unit_bytes)})"


def volume_split(num_bytes: int, split: Split | None) -> str:
    """Объём с единицей и его разбивка: «8,99 ГБ (↑1,2 ↓7,79)»."""
    return volume(num_bytes) + updown(split, unit_for(num_bytes)[1])


def traffic_month(limit: int) -> str:
    """Предел трафика в сводке условий: «100 ГБ в месяц»; без предела — «∞ ГБ в месяц»."""
    return f"{volume(limit) if limit else '∞ ГБ'} в месяц"


DISK_INDENT = " " * 7           # строки носителей — под строкой «📈 …»: «диск» встаёт под «CPU» (подобрано по экрану)


def pair(used: int, total: int) -> str:
    """Память или носитель, занято/всего: «548/1 000 МБ», «3,13/7,63 ГБ», «0,1/1,68 ТБ» — единица одна, в конце.
    Аргументы — байты."""
    unit, ub = unit_for(used, total)
    return f"{amount(used, ub)}/{amount(total, ub)} {unit}"


def disk_lines(disks: list[tuple[int, int]]) -> list[str]:
    """Строки носителей для панели: один — «диск 10/200 ГБ»; несколько — по два в строку, с номерами: «диск 1 -
    10/200 ГБ · диск 2 - 0,1/1,68 ТБ». `disks` — [(занято, всего)] в байтах."""
    pairs = [pair(used, total) for used, total in disks]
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
