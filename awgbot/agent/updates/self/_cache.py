"""_cache.py — сохранённый список выпусков, кэш метаданных, выбор цели под
замком и отметка последнего похода на GitHub.

Проверка по расписанию ходит на GitHub раз в день, неделю или месяц и
сохраняет список выпусков новее установленного, линии совместимости и тех,
на которых стоят агенты шлюзов (`fleet_gateway_versions`, и ниже линии —
иначе шлюз на прежнем выпуске выпал бы из набора), с метаданными и телами —
уведомлению нужен список изменений: по нему без сети набор обновлений
строит план, версии ролей в выпуске и цель кнопки.

Один замок на выбор и запись. Плановая проверка и кнопка решают в разных
потоках; выбор цели и запись его результата (`update_available_tag`, отметка
уведомления) — под одним замком процесса, иначе поздний поток перетёр бы
свежий вывод устаревшим.

Метаданные выпущенного тега не меняются — их кэш (`update_meta`) держится по
тегу и digest ассета.

Отметка похода на GitHub: бот без Telegram перезапускается каждые ~10 с, и
стартовая проверка на каждом старте шла бы на GitHub — строго периодический
запрос. Отметка — время похода (удачного или нет) и версия установки: после
обновления стартовая проверка идёт сразу (следующая ступень видна, не
дожидаясь утра).
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Optional

from awgbot.agent.updates.github.release import Release, parse_version
from awgbot.agent.updates.self._common import (AVAILABLE_KEY, BODY_MAX, CHECK_INTERVAL_S, CHECKED_KEY, LOCK,
                                               META_KEY, RELEASES_KEY, SCHEDULE_KEY, log)

if TYPE_CHECKING:
    from awgbot.agent.updates.self.ops import SelfUpdate


def meta_cache(su: SelfUpdate) -> dict[str, Any]:
    data = su.p.db().get_state_json(META_KEY, {})
    return data if isinstance(data, dict) else {}


def store(su: SelfUpdate, releases: list[Release], cache: Any) -> None:
    """Скачанный список (только новее установленного) и кэш метаданных — в
    state: по ним пересчёт без сети и следующая проверка без лишних запросов."""
    from awgbot.common.compat import COMPAT_FLOOR, version_key
    db = su.p.db()
    version = su.p.conf.installed()
    installed = parse_version(version)
    floor = version_key(COMPAT_FLOOR)
    # новее установленного — цель; сам установленный (и его база X.Y.Z) —
    # «сборка из выпуска»; в линии совместимости — версии ролей в выпуске
    # набора (шлюзы идут за сервером AWG и вниз); выпуски агентов шлюзов —
    # и ниже линии: по ним шлюз на прежнем выпуске остаётся участником
    # набора и догоняет (сервер 4.0.1 с линией 4.0.0, шлюзы на 3.4.0)
    bases = {v[:3] for v in su.p.hooks.fleet_gateway_versions()}
    newer = [r for r in releases if installed is not None
             and (r.version >= installed or r.version[:3] == installed[:3]
                  or r.version[:3] >= floor          # type: ignore[operator]  # линия — постоянная выпуска
                  or r.version[:3] in bases)]
    tags = {r.tag for r in newer}
    if isinstance(cache, dict):
        db.set_state(META_KEY, json.dumps(
            {t: v for t, v in cache.items() if t in tags}, ensure_ascii=False))
    # digest установки пуст (переход с выпуска, чей скрипт его не писал,
    # или предрелизная сборка того же номера), а установленная версия —
    # опубликованный выпуск: digest его ассета и есть тот, что качать при
    # переходе на эту версию из бэкапа
    own = next((r for r in releases if r.version == installed and r.sha256), None)
    if own is not None:
        su.p.marks.adopt_release_digest(version, own.sha256)
    db.set_state(RELEASES_KEY, json.dumps({
        "installed": version,
        "releases": [{"tag": r.tag, "title": r.title, "body": (r.body or "")[:BODY_MAX],
                      "asset_url": r.asset_url, "sha256": r.sha256, "sig_url": r.sig_url,
                      "meta": r.meta, "meta_bad": r.meta_bad, "withdrawn": r.withdrawn,
                      "prerelease": bool(r.prerelease)} for r in newer],
    }, ensure_ascii=False))


def check_note(su: SelfUpdate) -> None:
    """Проверка идёт в сеть — отметить время и версию (до запроса: оборванный
    остановкой поход тоже в счёт)."""
    import time
    su.p.db().set_state(CHECKED_KEY, json.dumps(
        {"version": su.p.conf.installed(), "at": int(time.time())}))


def check_recent(su: SelfUpdate) -> bool:
    """Прошлая проверка этой версии была меньше обычного интервала назад
    (updates.poll_schedule: сутки, неделя, месяц — по 28 дней): стартовой
    проверке в сеть не идти. Отметки нет, она другой версии, не разобрана
    или из будущего (часы отступили) — идти."""
    import time
    data = su.p.db().get_state_json(CHECKED_KEY, {})
    if not isinstance(data, dict) or data.get("version") != su.p.conf.installed():
        return False
    at = data.get("at")
    if not isinstance(at, int) or isinstance(at, bool):
        return False
    sch = str(su.p.settings.get(SCHEDULE_KEY, "day")).lower()
    interval = CHECK_INTERVAL_S.get("month" if sch == "never" else sch, CHECK_INTERVAL_S["day"])
    return 0 <= int(time.time()) - at < interval


def checked_at(su: SelfUpdate) -> Optional[int]:
    """Секунды эпохи последнего похода этой версии на GitHub; None — эта версия
    ещё не ходила или отметка не разобрана."""
    data = su.p.db().get_state_json(CHECKED_KEY, {})
    if not isinstance(data, dict) or data.get("version") != su.p.conf.installed():
        return None
    at = data.get("at")
    return at if isinstance(at, int) and not isinstance(at, bool) else None


def cached_releases(su: SelfUpdate, strict: bool = True) -> Optional[list[Release]]:
    """Сохранённый список (Release по возрастанию) или None: проверки не
    было или (strict) она была на другой установленной версии. Набору
    годится и список прежней версии (strict=False): выпуски линии в нём
    те же, а цели выше установленной выбор отсеивает сам."""
    data = su.p.db().get_state_json(RELEASES_KEY, {})
    if not isinstance(data, dict) or (strict and data.get("installed") != su.p.conf.installed()):
        return None
    out = []
    for r in data.get("releases") or []:
        ver = parse_version(str(r.get("tag") or "")) if isinstance(r, dict) else None
        if ver is None:
            continue
        meta = r.get("meta") if isinstance(r.get("meta"), dict) else None
        out.append(Release(tag=r["tag"], version=ver, body=str(r.get("body") or ""),
                           asset_url=r.get("asset_url"), sha256=r.get("sha256"),
                           title=str(r.get("title") or ""), meta=meta,
                           meta_bad=str(r.get("meta_bad") or ""),
                           withdrawn=str(r.get("withdrawn") or ""),
                           prerelease=bool(r.get("prerelease")),
                           sig_url=r.get("sig_url") or None))
    out.sort(key=lambda x: x.version)
    return out


def choose(su: SelfUpdate, installed: tuple[int, ...], releases: list[Release], role: str,
           ceiling: Optional[int]) -> Any:
    """Выбор цели и запись тега; зовётся под замком. Роль с набором —
    цель набора (fleet_pick): новейший выпуск для любой роли."""
    target = su.p.hooks.fleet_pick(installed, releases, ceiling)
    su.p.db().set_state(AVAILABLE_KEY, target.tag if target is not None else "")
    return target


def decide(su: SelfUpdate, installed: tuple[int, ...], releases: list[Release], role: str,
           ceiling: Optional[int]) -> Any:
    """decide для next_release: список пришёл из сети — сохранить и выбрать
    под замком."""
    tl = su.p.live.tl
    with LOCK:
        tl.decided = True
        store(su, releases, getattr(tl, "meta_cache", None))
        target = choose(su, installed, releases, role, ceiling)
        for r in su.p.github.skipped(installed, releases):
            log.warning("обновление: %s пропущен — %s", r.tag, r.skip_reason())
        return target
