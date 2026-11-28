"""target.py — цель обновления, проверка выпусков, «доступна» один раз на версию, почему на выпуск не встать.

Цель — последний выпуск своей линии с учётом обязательных ступеней, потолка поколения при идущем переезде и
метаданных выпусков. У сервера с набором цель — выпуск набора для любой роли выше выпуска набора (цель кнопки),
у шлюза — выпуск для шлюза. Выбор и запись его итога — под замком процесса. Сетевой отказ GitHub прежнюю цель не
стирает: «актуальна» и «не проверилось» — разное.

«Доступна» говорится один раз на версию (отметка — до выпуска события, в той же транзакции): «не более одного
раза» важнее, чем «гарантированно доставить» (пропуски закрывает кнопка проверки). Говорится только о цели новее
уже объявленной; о цели, которой мешает идущий переезд, — молчим и не помечаем (единственное уведомление о ней
не сгорает на кнопке, которая сейчас ведёт в отказ); ход к этой же цели откатился — его итог с «повторить» уже
сказан, и он и есть предложение.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from awgbot.agent.updates import store as st
from awgbot.agent.updates._ctx import Ctx
from awgbot.agent.updates._fleet import plan as fleet_plan
from awgbot.agent.updates._self import cache
from awgbot.agent.updates.github import listing, pick
from awgbot.agent.updates.github.release import Release, UpdateError, parse_version, plain
from awgbot.agent.updates.model import (ASSET, GENERATION, META_ASSET, REPO, Blocked, Checked, Gate, Skipped, Target,
                                        UpdatesState)
from awgbot.common import version
from awgbot.proto import events as ev
from awgbot.proto import release as own_release

log = logging.getLogger("awgbot.agent.updates")

_ROLLED = ("rolled_back", "rollback_failed")


def role(c: Ctx) -> str:
    return "gateway" if c.role == "gateway" else "main"


def names(c: Ctx) -> listing.Names:
    return listing.Names(repo=str(c.conf.get(REPO)), asset=str(c.conf.get(ASSET)), meta=str(c.conf.get(META_ASSET)))


def ceiling(c: Ctx) -> Optional[int]:
    """Потолок поколения цели: идёт переезд — не дальше его цели (иначе профили размазались бы по трём
    интерфейсам, а переводить такое нечем); переезда нет или модуля переезда в роли нет — потолка нет."""
    if c.migration is None:
        return None
    s = c.migration.state()
    if s.stage != "running":
        return None
    return int(s.generation) if s.generation is not None else int(c.migration.generation().applied)


def choose(c: Ctx, inst: tuple[int, ...], releases: list[Release]) -> Release | None:
    if c.fleet:
        return fleet_plan.pick(c, inst, releases, ceiling(c))
    return pick.pick_target(inst, releases, role(c), own_release.LINE, ceiling(c))


def scan(c: Ctx) -> tuple[Release | None, bool]:
    """Проверка на GitHub: (цель, GitHub не ответил). Своя сборка не из выпуска — целей нет и найденная цель не
    трогается, но список сохраняется: по нему, без сети, `gate` называет ступень по команде сервера `not_release`
    (без списка сверять было бы не с чем, и сборка не из выпуска ступень бы приняла)."""
    inst = cache.installed()
    if inst is None:
        return None, False
    meta = cache.meta_cache(c)
    try:
        got = listing.releases(c.net, names(c), inst, cache.line(), meta)
    except UpdateError as e:
        log.warning("обновления: GitHub не ответил: %s", e)
        return None, True
    if not pick.is_release_build(inst, got):
        with c.mem.lock:
            cache.save(c, got, meta)
        return None, False
    with c.mem.lock:
        cache.save(c, got, meta)
        target = choose(c, inst, got)
        c.store.put(st.AVAILABLE, target.tag if target is not None else "")
        for r in pick.skipped(inst, got):
            log.warning("обновление: %s пропущен — %s", r.tag, r.meta_bad or "нет метаданных выпуска")
    return target, False


def check(c: Ctx) -> Checked:
    """Проверка кнопкой — тоже поход на GitHub: отметка похода (`UpdatesState.checked`, «не чаще интервала» у
    стартовой проверки) ставится так же, как у такта."""
    cache.check_note(c)
    found, failed = scan(c)
    return Checked(target=None if found is None else Target(tag=found.tag, body=found.body), failed=failed)


def available(c: Ctx) -> str:
    """Последняя найденная цель, если она новее установленной (у набора — выпуска набора); пусто — иначе."""
    tag = c.store.get(st.AVAILABLE)
    base = fleet_plan.release(c) if c.fleet else ""
    have = parse_version(base or own_release.VERSION)
    want = parse_version(tag)
    if tag and have is not None and want is not None and want <= have:
        return ""
    return tag


def target(c: Ctx) -> Release | None:
    """Цель кнопки (набор) или ступень роли по сохранённому списку, без сети."""
    if c.fleet:
        return fleet_plan.target(c)
    inst = cache.installed()
    got = cache.cached(c)
    if inst is None or got is None or not pick.is_release_build(inst, got):
        return None
    return pick.pick_target(inst, got, role(c), own_release.LINE, ceiling(c))


def blocked_by(c: Ctx, tag: str, generation: int) -> Blocked | None:
    """Идёт переезд, а выпуск несёт поколение дальше его цели — обновляться нельзя до конца переезда."""
    top = ceiling(c)
    if top is None or not generation or generation <= top:
        return None
    return Blocked(why=GENERATION, tag=tag, generation=top, release_generation=generation)


def blocked(c: Ctx, rel: Release | None) -> Blocked | None:
    """Почему на цель сейчас не обновиться (`None` — можно или цели нет). Цели под потолком нет — причина,
    почему до выпуска выше потолка не дотянуться."""
    if rel is None:
        if c.migration is None or ceiling(c) is None:
            return None
        inst = cache.installed()
        got = cache.cached(c)
        if inst is None or got is None:
            return None
        rel = pick.pick_target(inst, got, role(c), own_release.LINE, None)
        if rel is None:
            return None
    return blocked_by(c, rel.tag, rel.awg_generation())


def gate(c: Ctx, tag: str) -> Gate | None:
    inst = cache.installed()
    want = parse_version(tag)
    if inst is not None and want is not None and want < inst:
        return Gate(why="older", need=own_release.VERSION)
    # своя сборка не из выпуска — раньше прочих сверок (как ступень шлюза 4.2.0): у такой сборки метаданных выпусков
    # нет, и сверка линии назвала бы не ту причину; судит список этой же версии (прежней — ещё не знает новой)
    own = cache.cached(c)
    if inst is not None and own is not None and not pick.is_release_build(inst, own):
        return Gate(why="not_release")
    rel = cache.release_of(c, tag)
    if rel is None or inst is None:
        return None                                    # выпуска нет в сохранённом списке — сверять не с чем
    if rel.line() != own_release.LINE:
        return Gate(why="line", need=rel.line())
    req = rel.requires(role(c))
    if req is not None and inst < req:
        return Gate(why="requires", need=".".join(str(x) for x in req))
    gen = rel.awg_generation()
    if c.role == "gateway":
        have = version.supply(c.lock).generation
        if gen and have and gen != have:
            return Gate(why="generation", need=str(have))
    elif blocked_by(c, rel.tag, gen) is not None:
        return Gate(why="generation", need=str(ceiling(c)))
    return None


def skipped(c: Ctx) -> list[Skipped]:
    got = cache.cached(c)
    inst = cache.installed()
    if got is None or inst is None:
        return []
    return [Skipped(tag=r.tag, why="meta_bad", detail=r.meta_bad[:300]) if r.meta_bad
            else Skipped(tag=r.tag, why="no_meta") for r in pick.skipped(inst, got)]


def state(c: Ctx) -> UpdatesState:
    tgt = target(c)
    at = cache.checked_at(c)
    checked = None if at is None else c.clock.moment(datetime.fromtimestamp(at, timezone.utc))
    return UpdatesState(available=available(c), target=tgt.tag if tgt is not None else "",
                        muted=c.store.get(st.MUTED) == "1", checked=checked,
                        blocked=blocked(c, tgt), skipped=skipped(c))


def notify(c: Ctx, found: Release | None) -> bool:
    """«Доступна» о найденной цели — один раз на версию; ответ — сказано этим вызовом."""
    if found is None or c.store.get(st.MUTED) == "1":
        return False
    with c.mem.lock:
        if c.store.get(st.AVAILABLE) != found.tag:
            return False                               # пока решали, цель пересчитали — объявит пересчёт
        done = parse_version(c.store.get(st.NOTIFIED))
        want = parse_version(found.tag)
        if done is not None and (want is None or want <= done):
            return False
        if blocked(c, found) is not None:
            return False
        run = c.store.get_dict(st.RUN) if c.fleet else {}
        with c.store.tx():
            c.store.put(st.NOTIFIED, found.tag)
            if str(run.get("tag") or "") == found.tag and run.get("state") in _ROLLED:
                return False
            fields: dict[str, object] = {"version": plain(found.tag), "installed": plain(own_release.VERSION),
                                         "repo": str(c.conf.get(REPO))}
            if found.body:
                fields["body"] = found.body
            c.events.emit(ev.evt_softwareUpdate_available, "", fields)
    return True


def tick_check(c: Ctx) -> None:
    """Такт проверки: отметка похода, список с GitHub, цель, «доступна» один раз на версию."""
    cache.check_note(c)
    found, failed = scan(c)
    if not failed:
        notify(c, found)


__all__ = ["available", "blocked", "blocked_by", "ceiling", "check", "choose", "gate", "names", "notify", "role",
           "scan", "skipped", "state", "target", "tick_check"]
