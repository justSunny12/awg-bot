"""remarks.py — замечания при запуске шлюза о его обвязке (модуль gw.host).

- `no_link_conf` — конфига линка нет (`link.gw_link_get("link")` ответил «нет»): линк не поднимется (данные:
  `iface` — интерфейс линка из строк юнита обвязки; не названы или не прочитаны — имя по умолчанию). Конфиг есть,
  но не прочитан, — не «нет конфига»;
- `guard_unit_off` — юнит обвязки не включён на автозагрузку: после перезагрузки обвязка не восстановится;
- `no_client_subnet` — подсети пользователей нет в строках юнита обвязки: проверка маскарада выключена;
- `guard_failed` / `guard_not_started` — таблицы `awg_gw_guard` нет: прогон юнита обвязки не удался (в том числе упавший
  прогон ждёт перезапуска или идёт прогон после отказа — `checks.script_failed`) / юнит не запущен. Юнит запускается
  (первый прогон идёт или запуск ждёт очереди systemd: после перезагрузки обвязка ждёт аплинк) — молчим: жалоба на то,
  что вот-вот появится, приходила бы после каждой перезагрузки. Таблицы нет, а юнит отработал и включён, — замечания
  нет: другой причины у нынешней обвязки нет, слов под неё тоже;
- `guard_script_failed` — таблица стоит, а прогон юнита обвязки не удался: при старте системы таблицу до сети
  грузит файл прошлого прогона, и одно её наличие обвязку не доказывает (запускается юнит — молчим, как выше).

Служба хоста или systemd не ответили — замечания о том, чего не узнать, нет. Факты — те же чтения, что делает
обход обвязки; новых программ на хосте замечания не зовут. Места строк — одна таблица `RANKS` по порядку
замечаний шлюза выпуска 4.2 (перед ними — автозагрузка частей, `health`).
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.host._host import Rig, Routes
from awgbot.agent.gw.host.probe import checks, reads
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.kernel.wiring import Remark
from awgbot.core.link.model import GwEnv
from awgbot.core.unit.model import UnitState

log = logging.getLogger("awgbot.agent.gw")

RANKS: Final = {"no_link_conf": 30, "guard_unit_off": 40, "no_client_subnet": 50, "guard_failed": 60,
                "guard_not_started": 60, "guard_script_failed": 60}
_STARTING: Final = frozenset({"activating", "reloading", "deactivating"})


def _r(code: str, **data: int | str) -> Remark:
    return Remark(code, RANKS[code], data)


def _guard(routes: Routes, unit: UnitState | None) -> Remark | None:
    try:
        present = routes.gw_table().present
    except HostRefused as e:
        log.warning("замечания при запуске: таблица обвязки не прочитана: %s", e)
        return None
    if present:
        # таблица при старте системы грузится из файла прошлого прогона и стоит и при упавшей обвязке
        return _r("guard_script_failed") if checks.script_failed(unit) else None
    # упавший прогон, ждущий перезапуска, и прогон после отказа systemd показывает `activating` — разбор отказа
    # раньше молчания запуска
    if checks.script_failed(unit):
        return _r("guard_failed")
    if unit is None or not unit.active or unit.active in _STARTING or unit.job:
        return None
    if unit.active == "inactive" or unit.file_state in ("disabled", "masked"):
        return _r("guard_not_started")
    return None


def remarks(rig: Rig, routes: Routes) -> tuple[Remark, ...]:
    out: list[Remark] = []
    env: GwEnv | None = reads.env(rig)
    try:
        if rig.gw_link_get("link") is None:
            out.append(_r("no_link_conf", iface=reads.link_if(env)))
    except HostRefused as e:
        log.warning("замечания при запуске: конфиг линка не прочитан: %s", e)
    unit: UnitState | None
    try:
        unit = rig.unit_state()
    except HostRefused as e:
        log.warning("замечания при запуске: юнит обвязки не прочитан: %s", e)
        unit = None
    # systemd ответил — по `active`, как у соседних разборов; юнита нет (файла юнита нет — слово пусто) — выключен
    if unit is not None and unit.active and not reads.enabled_of(unit):
        out.append(_r("guard_unit_off"))
    if env is not None and env.client_subnet is None:
        out.append(_r("no_client_subnet"))
    guard = _guard(routes, unit)
    if guard is not None:
        out.append(guard)
    return tuple(out)


__all__ = ["RANKS", "remarks"]
