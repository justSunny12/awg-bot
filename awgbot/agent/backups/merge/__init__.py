"""merge — слияние возврата пользователей с резерва операцией модуля (`backups.merge_return`).

Тело — трёхстороннее слияние `reserve.py` по правилам колонок `policy.py`; операцию зовёт резерв на шаге
слияния возврата: реплика ложится в живую базу на месте, отметка слитого эпизода (`merge_episode` своей
таблицы состояния) — той же транзакцией. После коммита — правила данных владельцев по слитому: маски
причин и доступ адресов устройств (`blocks.merge`), причины по трафику (`traffic.recheck`), сроки
(`subscription.recheck`). Отказ сверки владельца слитое не откатывает: строка журнала, остальное доделает
такт владельца. Отчёт — типом договора (`MergeReport`); счёты «таблица → строк» — строкой журнала.
"""
from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
from datetime import timedelta
from typing import Any, Final, Mapping, Sequence

from awgbot.agent.backups import _time
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.merge import reserve as _body
from awgbot.agent.backups.model import ORPHANS, UNRULED, Episode, LostRow, MergeReport
from awgbot.agent.backups.store import EPISODE
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.backups")

DEVICES_MAX: Final = 4096                  # устройств в одном вызове сверки (`DeviceSet`)
PROFILES_MAX: Final = 1000                 # профилей в одном вызове сверки (`ProfileSet`)
LOST_MAX: Final = 256


def _text(value: Any, limit: int) -> str:
    return "" if value is None else str(value)[:limit]


def _lost(row: Mapping[str, Any]) -> LostRow:
    if row.get("kind") == "orphan":
        return LostRow(kind="orphan", table=str(row["table"]), id=int(row["id"]), name=_text(row.get("name"), 64),
                       owner=_text(row.get("owner"), 64))
    return LostRow(kind="conflict", table=str(row["table"]), id=int(row["id"]), name=_text(row.get("name"), 64),
                   column=_text(row.get("column"), 64), value=_text(row.get("value"), 256),
                   owner=_text(row.get("owner"), 64))


def _ids(db: str) -> tuple[list[int], list[int]]:
    """Профили (кроме служебного) и устройства слитой базы — сверкам владельцев."""
    with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        profiles = [int(r[0]) for r in con.execute("SELECT id FROM clients WHERE is_service = 0 ORDER BY id")]
        devices = [int(r[0]) for r in con.execute("SELECT id FROM devices ORDER BY id")]
    return profiles, devices


def _chunks(items: Sequence[int], size: int) -> list[list[int]]:
    return [list(items[i:i + size]) for i in range(0, len(items), size)] or []


def _recheck(ctx: Ctx, cur: str) -> None:
    try:
        profiles, devices = _ids(cur)
    except sqlite3.Error as e:
        log.warning("слияние возврата: слитое не прочитано для сверок: %s", e)
        return
    try:
        for part in _chunks(devices, DEVICES_MAX):
            ctx.blocks.merge(part)
    except Exception as e:                               # noqa: BLE001 — слитое не откатывается
        log.warning("слияние возврата: blocks.merge не прошёл: %s", e)
    try:
        for part in _chunks(profiles, PROFILES_MAX):
            ctx.traffic.recheck(part)
    except Exception as e:                               # noqa: BLE001
        log.warning("слияние возврата: traffic.recheck не прошёл: %s", e)
    try:
        for part in _chunks(profiles, PROFILES_MAX):
            ctx.subscription.recheck(part)
    except Exception as e:                               # noqa: BLE001
        log.warning("слияние возврата: subscription.recheck не прошёл: %s", e)


def _month(ctx: Ctx) -> _body.Month:
    prev = (_time.local_now(ctx).replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    return _body.Month(prev=prev, moment=ctx.clock.moment())


def merge_return(ctx: Ctx, cur: str, base: str, rep: str, no_delete: bool, episode: Episode | None) -> MergeReport:
    mark = (EPISODE, str(int(episode))) if episode is not None else None
    try:
        rpt = _body.merge(cur, base, rep, month=_month(ctx), no_delete=no_delete, mark=mark)
    except _body.MergeError as e:
        log.warning("слияние возврата не прошло: %s", e)
        if e.why == UNRULED:
            raise ApiError("failed", {"why": UNRULED, "table": str(e.data.get("table") or "")}) from e
        if e.why == ORPHANS:
            raise ApiError("failed", {"why": ORPHANS, "tables": [str(t) for t in e.data.get("tables") or ()]}) from e
        raise
    log.info("слияние возврата: %s", json.dumps({"inserted": rpt.inserted, "deleted": rpt.deleted,
                                                  "updated": rpt.updated, "remapped": rpt.remapped,
                                                  "appended": rpt.appended}, ensure_ascii=False, sort_keys=True))
    _recheck(ctx, cur)
    return MergeReport(profiles=int(rpt.inserted.get("clients", 0)), devices=int(rpt.inserted.get("devices", 0)),
                       extensions=int(rpt.updated.get("client_subscription", 0)),
                       blocks=int(rpt.appended.get("client_block_histories", 0)),
                       lost=[_lost(x) for x in rpt.lost[:LOST_MAX]], month_archived=int(rpt.month_archived))


def merged(ctx: Ctx) -> Episode | None:
    got = ctx.store.get(EPISODE)
    try:
        n = int(got)
    except ValueError:
        return None
    return n if n >= 1 else None


def merged_forget(ctx: Ctx) -> None:
    ctx.store.drop(EPISODE)


__all__ = ["merge_return", "merged", "merged_forget"]
