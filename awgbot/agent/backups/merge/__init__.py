"""
merge/ — слияние распакованного бэкапа с текущим состоянием хоста перед
раскладкой (`awg-bot restore`, после остановки сервиса): data — база, recheck
— пересчёт по фактическому времени, files — app.yaml, env, конфиги
интерфейсов и линков, ui — следы интерфейса бота (файл приёма его хранилища),
report — итог для маркера восстановления. Там же —
трёхстороннее слияние возврата пользователей с резерва (reserve, правила
колонок — policy).

Читает остановленное живое состояние, пишет только в распакованный бэкап:
отказ на любом шаге — живое не тронуто. План — тот же, что бот показал в
вопросе (backup/plan.py).

Соседей, которые ещё в прежнем слое (сторожа метки копии, слои базы и AWG,
слотовые ключи, общие имена строк пары, место плана), части пакета не
импортируют и ниоткуда не получают молча: их отдаёт вызывающий портами
(`_ports`) — первым аргументом `run` (слияние копии с хостом) и
`reserve.merge` (слияние возврата); настройки установки и часы показа — свои
импорты, читаются в момент вызова.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from typing import Any

from awgbot.common import config

from .. import plan as _plan
from . import data, files, recheck, ui
from ._ports import Ports
from .report import REPORT_NAME, build_report


class MergeError(RuntimeError):
    """Слияние не прошло: живое не тронуто."""


def _finalize(db_path: str) -> None:
    """База — одним файлом: раскладка кладёт только bot.db."""
    con = sqlite3.connect(db_path)
    try:
        con.execute("PRAGMA journal_mode = DELETE")
    finally:
        con.close()


def run(nb: Ports, copy_dir: str, *, cur_db: str | None = None, conf_dir: str | None = None,
        env_path: str | None = None, awg_dir: str | None = None, root_dir: str | None = None,
        client_if: str | None = None, now: datetime | None = None,
        expect: dict[str, Any] | None = None) -> dict[str, Any]:
    """Слить бэкап в copy_dir с текущим; итог — в copy_dir/restore-merge.json.
    nb — соседи слияния (`_ports.Ports`). expect — план, который человек видел в
    вопросе: после остановки сервиса он обязан совпасть (иначе отказ, ничего не
    изменилось)."""
    cur_db = cur_db or str(config.DB_PATH)
    conf_dir = conf_dir or str(config.CONF_DIR)
    env_path = env_path or (str(config.ENV_PATH) if config.ENV_PATH is not None else "")
    awg_dir = awg_dir or config.AWG_DIR
    root_dir = root_dir or nb.site.root_dir()
    client_if = client_if or config.AWG_INTERFACE
    try:
        with open(os.path.join(copy_dir, nb.label.META_NAME), encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        meta = None
    err = nb.label.check(meta, chat=False, db=nb.label.copy_base(copy_dir))     # какая в копии база — по её заголовку
    if err:
        raise MergeError(err)
    if not os.path.exists(os.path.join(copy_dir, "state", "bot.db")):
        raise MergeError("в резервной копии нет базы")
    p = _plan.plan_for_dir(meta, copy_dir, cur_db=cur_db, conf_dir=conf_dir, awg_dir=awg_dir,
                           root_dir=root_dir, now=now, site=nb.site)
    if expect is not None and _plan.Plan.from_dict(expect).signature() != p.signature():
        raise MergeError("с момента вопроса на сервере изменились шлюзы или база — резервная копия не применена")
    out: dict[str, Any] = {"lost": [], "recheck": {}, "moved": {}, "dead": set()}

    def build(result: str, copy_db: str) -> None:
        if p.same_line:
            data.merge_same(nb.slotkeys, result, copy_db, cur_db, p)
        else:
            out["lost"] = data.merge_other(nb.slotkeys, nb.profiles, result, copy_db, cur_db, p, out)
            out["recheck"] = recheck.recheck(nb.legacy, nb.bits, result)
        _finalize(result)

    provision = (not p.same_line and bool(_plan.conf_value(os.path.join(copy_dir, "state", "conf", "app.yaml"),
                                                          ("routing", "gw_interface")))
                 and not _plan.conf_value(os.path.join(conf_dir, "app.yaml"), ("routing", "gw_interface")))
    try:
        db_path = data.replace_db(copy_dir, build)
        files.merge_app_yaml(copy_dir, conf_dir, p.same_line)
        files.merge_env(copy_dir, env_path, p)
        files.merge_link_files(copy_dir, p, awg_dir=awg_dir, root_dir=root_dir)
        files.merge_iface_confs(nb.confs, copy_dir, p, awg_dir=awg_dir, link_ifs={s.link_if for s in p.slots},
                                client_if=client_if, transplanted=out["moved"],
                                lost_pubs={d.get("pub", "") for d in out["lost"]} | out["dead"])
        ui.lay(copy_dir, p.same_line)
    except (sqlite3.Error, OSError, RuntimeError) as e:
        raise MergeError(f"слияние не прошло: {e}") from e
    report = build_report(p, db_path, out["lost"], out["recheck"])
    report["provision"] = provision          # новый сервер: обвязка РФ-доступа из бэкапа — развернуть до линков
    with open(os.path.join(copy_dir, REPORT_NAME), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)
    return report


__all__ = ["run", "MergeError", "REPORT_NAME"]
