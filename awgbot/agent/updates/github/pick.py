"""pick.py — часть пакета github (см. __init__): выбор цели обновления роли
по списку релизов — минимумы, потолок поколения, условие на версию другой
роли, релизная ли сборка, пропущенные релизы. Чистый выбор: сеть и настройки
установки — у `fetch.GitHub` (`next_release` зовёт выбор отсюда)."""
from __future__ import annotations

from typing import Any, Callable, Optional

from .release import Release

# peer(need) → выполнено ли условие «другая сторона не ниже need»: версии
# другой роли знает вызывающий (домен), здесь — только выбор по списку.
Peer = Callable[[tuple[int, ...]], bool]


# decide(installed, releases, role, max_generation) → цель: выбор целиком у
# вызывающего — версии другой стороны он читает ПОСЛЕ ответа GitHub и решает
# под своим замком вместе с записью результата (domain/selfupdate/cache.py).
Decide = Callable[[tuple[int, ...], list[Release], str, Optional[int]], Optional[Release]]


def _is_release_build(installed: tuple[int, ...], releases: list[Any]) -> bool:
    """Установленная версия — из релизов? Точное совпадение тега либо та же
    база X.Y.Z у любого хотфикса X.Y.Z.N: снятый с GitHub релиз (так убрали
    v2.19.0 с битым усыновлением резолвера) не должен глушить обновления у
    тех, кто его успел поставить, — иначе они застревают на нём навсегда,
    а именно им хотфикс и нужен. Кастомная сборка с чужим номером по-прежнему
    молчит. releases — Release или кортежи версий."""
    vers = [getattr(r, "version", r) for r in releases]
    if any(v == installed for v in vers):
        return True
    base = installed[:3]
    return any(v[:3] == base and v != installed for v in vers)


def _barrier(installed: tuple[int, ...], releases: list[Release]) -> Optional[tuple[int, ...]]:
    """Версия первого пропущенного релиза новее установленного (метаданные не
    прочитаны) или None. Это барьер для обеих ролей: адресаты, минимум и
    условие на другую роль у него неизвестны — прыгать через него нельзя,
    иначе хост перешагнул бы ступень, о которой ничего не знает."""
    return next((r.version for r in sorted(releases, key=lambda x: x.version)
                 if r.version > installed and not r.usable()), None)


def _newer(installed: tuple[int, ...], releases: list[Release], role: str,
           max_generation: Optional[int]) -> list[Release]:
    """Релизы новее установленного, адресованные роли, под потолком поколения
    и ниже первого пропущенного (_barrier)."""
    barrier = _barrier(installed, releases)
    # снятый и предварительный выпуск — не цель и не ступень (барьером не
    # становится: метаданные прочитаны)
    newer = [r for r in releases if r.version > installed and r.applies_to(role) and not r.not_target
             and (barrier is None or r.version < barrier)]
    if max_generation is not None:
        newer = [r for r in newer if r.awg_generation() <= max_generation]
    return newer


def _chain_need(installed: tuple[int, ...], newer: list[Release], target: Release,
                role: str) -> Optional[tuple[int, ...]]:
    """Наибольшее условие на другую сторону по цепочке: все адресованные роли
    релизы от установленного до target включительно. Хотфиксы условий не
    несут (Release.needs) — но и не обходят условие своей базы: оно в цепочке."""
    return max((r.needs(role) for r in newer                     # type: ignore[type-var]  # без None: фильтр
                if installed < r.version <= target.version and r.needs(role)), default=None)


def _gate(installed: tuple[int, ...], newer: list[Release], role: str,
          peer: Peer) -> tuple[Optional[Release], Optional[Release]]:
    """(новейший допустимый, новейший ждущий) — от новейшего к старшему, первый
    с выполненной цепочкой условий; первый невыполненный — тот, что ждёт."""
    waiting = None
    for target in reversed(newer):
        need = _chain_need(installed, newer, target, role)
        if need is None or peer(need):
            return target, waiting
        if waiting is None:
            waiting = target
    return None, waiting


def pick_target(installed: tuple[int, ...], releases: list[Release], role: str,
                max_generation: Optional[int] = None,
                peer: Optional[Peer] = None) -> Optional[Release]:
    """Чистый выбор цели по списку (см. next_release). releases — по возрастанию.

    peer — условие на другую сторону: цель — новейший релиз, у которого
    выполнены условия всей цепочки от установленного (§ «сверка» в шапке
    пакета); затем — понижение по минимумам, как без условия. Понижение
    условие не нарушает: цепочка пониженной цели — часть цепочки допустимой.
    Без peer — выбор как до сверки, байт в байт."""
    newer = _newer(installed, releases, role, max_generation)
    if not newer:
        return None
    target = newer[-1]
    if peer is not None:
        target, _ = _gate(installed, newer, role, peer)                 # type: ignore[assignment]  # None — ниже
        if target is None:
            return None
    while True:
        chain = [r for r in newer if r.version <= target.version]
        required = max((r.requires(role) for r in chain if r.requires(role)),  # type: ignore[type-var]
                       default=None)
        if required is None or installed >= required:
            break
        lowered = next((r for r in chain if r.version >= required), None)
        if lowered is None or lowered.version == target.version:
            break
        target = lowered
    return target


def waiting_target(installed: tuple[int, ...], releases: list[Release], role: str,
                   max_generation: Optional[int] = None,
                   peer: Optional[Peer] = None) -> Optional[Release]:
    """Новейший релиз роли, который ждёт другую сторону (его цепочка условий
    не выполнена), или None. Без peer — ничего не ждёт."""
    if peer is None:
        return None
    newer = _newer(installed, releases, role, max_generation)
    return _gate(installed, newer, role, peer)[1] if newer else None


def chain_need(installed: tuple[int, ...], releases: list[Release], target: Release, role: str,
               max_generation: Optional[int] = None) -> Optional[tuple[int, ...]]:
    """Какая версия другой стороны нужна, чтобы дойти до target: наибольшее
    условие по цепочке от установленного. None — условий нет."""
    return _chain_need(installed, _newer(installed, releases, role, max_generation), target, role)


def skipped(installed: tuple[int, ...], releases: list[Release]) -> list[Release]:
    """Релизы новее установленного, которые не рассматриваются: метаданные не
    прочитаны (битый ассет или его нет с META_ONLY_FROM). Чьи они — не знаем:
    адресаты как раз в метаданных; первый из них — барьер для выбора цели
    (_barrier)."""
    return [r for r in releases if r.version > installed and not r.usable()]
