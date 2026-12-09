"""_aim.py — выпуск набора, цель кнопки и потолок поколения: выбор по сохранённому списку, без сети.

Общее своей установки и набора: у сервера с набором цель своей установки — цель набора (`_self/target`), а ход набора
и его шаг сервера берут тот же выпуск набора, ту же цель кнопки и тот же потолок поколения (`_fleet`). Выбор лежит
ниже обеих частей, поэтому они опираются на него, а не друг на друга; сам он берёт только сохранённый список
(`_cache`) и выпуски на GitHub.

Выпуск набора — версия сервера AWG; выпуск только для шлюзов не двигает версию сервера, и после зафиксированного
хода к нему выпуском набора остаётся его тег — пока версия сервера в нём та же, что стоит. Цель кнопки — новейший
рассматриваемый выпуск своей линии для любой роли выше выпуска набора (барьер непрочитанных и потолок поколения —
как у выбора цели роли).
"""
from __future__ import annotations

from typing import Optional

from awgbot.agent.updates import _cache as cache
from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates.github import pick as pk
from awgbot.agent.updates.github.release import Release, parse_version, tag_of
from awgbot.proto import release as own_release


def ceiling(c: Ctx) -> Optional[int]:
    """Потолок поколения цели: идёт переезд — не дальше его цели (иначе профили размазались бы по трём
    интерфейсам, а переводить такое нечем); переезда нет или модуля переезда в роли нет — потолка нет."""
    if c.migration is None:
        return None
    if c.migration.state().stage != "running":
        return None                                  # поколение — чтение службы хоста: только при идущем переезде
    g = c.migration.generation()
    return int(g.aim) if g.aim is not None else int(g.applied)


def releases(c: Ctx) -> Optional[list[Release]]:
    return cache.cached(c, strict=False)


def release_of(c: Ctx, tag: str) -> Release | None:
    return cache.release_of(c, tag)


def release(c: Ctx) -> str:
    """Выпуск набора — тег; пусто — сервер не на сборке из выпуска или выпуски ещё не проверялись."""
    inst = cache.installed()
    got = releases(c)
    if inst is None or got is None or not pk.is_release_build(inst, got):
        return ""
    kept = c.store.get(st.RELEASE)
    want = parse_version(kept)
    if want is not None and want > inst:
        main = pk.role_target(got, "main", want, own_release.LINE)
        if main is not None and main.version == inst:
            return tag_of(kept)
    return tag_of(own_release.VERSION)


def pick(c: Ctx, inst: tuple[int, ...], got: list[Release], ceiling: Optional[int]) -> Release | None:
    """Цель кнопки по списку: новейший выпуск своей линии для любой роли выше выпуска набора."""
    base = parse_version(release(c) or "") or inst
    stop = pk.barrier(inst, got)
    best: Release | None = None
    for r in got:
        if r.version <= base or (stop is not None and r.version >= stop):
            continue
        if r.not_target or r.line() != own_release.LINE or not (r.applies_to("main") or r.applies_to("gateway")):
            continue
        if ceiling is not None and r.awg_generation() > ceiling:
            continue
        if best is None or r.version > best.version:
            best = r
    return best


def target(c: Ctx, top: Optional[int]) -> Release | None:
    """Цель кнопки без сети — по сохранённому списку; `None` — обновлять не на что. `top` — потолок поколения,
    прочитанный вызывающим (`ceiling`): поколение — чтение службы хоста, и вызывающий читает его один раз до
    первой своей записи."""
    inst = cache.installed()
    got = releases(c)
    if inst is None or got is None or not pk.is_release_build(inst, got):
        return None
    return pick(c, inst, got, top)


__all__ = ["ceiling", "pick", "release", "release_of", "releases", "target"]
