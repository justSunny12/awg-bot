"""pick.py — чистый выбор по списку выпусков: цель роли (минимумы, потолок поколения, своя линия), версия роли в
выпуске, сборка ли из выпуска, пропущенные выпуски. Сеть и состояние — у вызывающих.

Модель — «последний, с обязательными ступенями»: цель — последний выпуск своей линии новее установленного,
адресованный роли; промежуточные ступени ничего не добавляют (ядро прибито к поставке, схема у минимума полная).
Минимум роли у любого из пропускаемых выпусков, которого установленная версия не достигла, опускает цель до
ближайшего выпуска роли не ниже него; у той ступени может быть свой минимум — цепочка. Выпуск, чьи метаданные не
прочитаны, — барьер для обеих ролей: адресаты и минимум у него неизвестны, прыгать через него нельзя. Выпуск другой
линии — не цель и не ступень: набор ведёт ход только внутри линии.
"""
from __future__ import annotations

from typing import Optional, Sequence

from .release import Release


def is_release_build(installed: tuple[int, ...], releases: Sequence[Release | tuple[int, ...]]) -> bool:
    """Установленная версия — из выпусков? Точное совпадение тега либо та же база X.Y.Z у любого хотфикса
    X.Y.Z.N: снятый с GitHub выпуск не должен глушить обновления у тех, кто его успел поставить (именно им хотфикс
    и нужен). Своя сборка с чужим номером молчит."""
    vers = [r.version if isinstance(r, Release) else r for r in releases]
    if any(v == installed for v in vers):
        return True
    base = installed[:3]
    return any(v[:3] == base and v != installed for v in vers)


def barrier(installed: tuple[int, ...], releases: Sequence[Release]) -> Optional[tuple[int, ...]]:
    """Версия первого непрочитанного выпуска новее установленного; `None` — такого нет."""
    return next((r.version for r in sorted(releases, key=lambda x: x.version)
                 if r.version > installed and not r.usable()), None)


def newer(installed: tuple[int, ...], releases: Sequence[Release], role: str, line: str,
          max_generation: Optional[int]) -> list[Release]:
    """Выпуски своей линии новее установленного, адресованные роли, под потолком поколения и ниже барьера."""
    stop = barrier(installed, releases)
    out = [r for r in releases if r.version > installed and r.applies_to(role) and not r.not_target
           and r.line() == line and (stop is None or r.version < stop)]
    if max_generation is not None:
        out = [r for r in out if r.awg_generation() <= max_generation]
    return sorted(out, key=lambda r: r.version)


def pick_target(installed: tuple[int, ...], releases: Sequence[Release], role: str, line: str,
                max_generation: Optional[int] = None) -> Optional[Release]:
    """Цель роли по списку (по возрастанию) — с понижением по минимумам цепочки."""
    chain_all = newer(installed, releases, role, line, max_generation)
    if not chain_all:
        return None
    target = chain_all[-1]
    while True:
        chain = [r for r in chain_all if r.version <= target.version]
        required = max((req for r in chain if (req := r.requires(role)) is not None), default=None)
        if required is None or installed >= required:
            return target
        lowered = next((r for r in chain if r.version >= required), None)
        if lowered is None or lowered.version == target.version:
            return target
        target = lowered


def role_target(releases: Sequence[Release], role: str, upto: tuple[int, ...], line: str) -> Optional[Release]:
    """Версия роли в выпуске: новейший выпуск своей линии ≤ `upto`, адресованный роли; `None` — такого нет.
    Снятые и предварительные ниже `upto` — не версия роли; сам выпуск `upto` годится и снятым (сервер на нём)."""
    best: Optional[Release] = None
    for r in releases:
        if r.not_target and r.version != upto:
            continue
        if r.line() != line:
            continue
        if r.version <= upto and r.applies_to(role) and (best is None or r.version > best.version):
            best = r
    return best


def skipped(installed: tuple[int, ...], releases: Sequence[Release]) -> list[Release]:
    """Выпуски новее установленного, которые не рассматриваются: метаданные не прочитаны (битый ассет, нет
    ассета, нет линии). Первый из них — барьер."""
    return [r for r in releases if r.version > installed and not r.usable()]


__all__ = ["barrier", "is_release_build", "newer", "pick_target", "role_target", "skipped"]
