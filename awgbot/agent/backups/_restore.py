"""_restore.py — отложенная копия под отпечатком, подготовка и запуск восстановления, уборка.

Присланная копия ждёт ответа человека на диске шифрованной, а не в памяти диалога: любой сброс диалога
стирал бы её, и кнопка отвечала бы «нет файла». Каталог — `restore/` в каталоге копий (0700): файл
`pending-<отпечаток>.bin` (0600) и рядом его план с моментом, когда копию отложили. Срок — час, одна за
раз: новая вытесняет прежнюю (её вопрос уже помечен «не актуально»).

Запуск: копия — на место восстановления (`restore-pending.tgz.enc` прямо в каталоге копий, 0600) и
рядом план, который человек видел в вопросе (после остановки службы слияние сверит его с текущим);
затем служба хоста ставит сценарий восстановления установленным кодом (`update.restore`) вне процесса
агента. Не принят — подготовленное и отложенная копия убираются этим же вызовом: файл с ключами на
диске не задерживается. Осиротевшее подготовленное (процесс оборвался между подготовкой и запуском)
убирает такт `backups.sweep`.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final, NoReturn

from awgbot.agent.backups import _files
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups.model import INSTALLING, LAUNCH, NO_FILE, RUNNING, RestoreReady
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError

STASH_DIR: Final = "restore"
STASH_TTL: Final = 3600
PENDING: Final = "restore-pending.tgz.enc"
PLAN: Final = "restore-pending.plan.json"
PREPARED_AT: Final = "prepared_at"         # момент подготовки в файле плана — такту уборки
ORPHAN_S: Final = 3600


def failed(why: str, **data: Any) -> NoReturn:
    raise ApiError("failed", {"why": why, **data})


def host_data(e: HostRefused) -> dict[str, Any]:
    """Поля `HostRefusal` в данных отказа операции: причина службы хоста — `host_why` (ключ `why` занят
    кодом самого отказа)."""
    r = e.refusal
    return {"op": r.op, "code": r.code, "host_why": r.why, "detail": r.detail, "path": r.path}


@dataclass(frozen=True)
class Stashed:
    blob: bytes
    plan: dict[str, Any]
    created_at: str


def _dir(ctx: Ctx) -> Path:
    return ctx.paths.copies / STASH_DIR


def _paths(ctx: Ctx, fp: str) -> tuple[Path, Path]:
    d = _dir(ctx)
    return d / f"pending-{fp}.bin", d / f"pending-{fp}.json"


def stash(ctx: Ctx, fp: str, blob: bytes, plan: dict[str, Any], created_at: str) -> None:
    """Отложить копию под отпечатком; прежние — прочь."""
    d = _dir(ctx)
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    keep = {p.name for p in _paths(ctx, fp)}
    for old in d.glob("pending-*"):
        if old.name not in keep:
            _files.remove(old)
    bin_p, meta_p = _paths(ctx, fp)
    _files.write_private(bin_p, blob)
    meta = {"plan": plan, "created_at": created_at, "at": ctx.clock.moment()}
    _files.write_private(meta_p, json.dumps(meta, ensure_ascii=False).encode("utf-8"))


def _expired(ctx: Ctx, at: object) -> bool:
    try:
        return ctx.clock.now().timestamp() - ctx.clock.parse(str(at)).timestamp() > STASH_TTL
    except ValueError:
        return True


def stashed(ctx: Ctx, fp: str) -> Stashed | None:
    """Отложенная копия по отпечатку; нет или срок вышел (тогда она убирается) — `None`."""
    if not fp:
        return None
    bin_p, meta_p = _paths(ctx, fp)
    try:
        meta = json.loads(_files.read(meta_p).decode("utf-8"))
        if not isinstance(meta, dict):
            return None
        if _expired(ctx, meta.get("at")):
            drop(ctx, fp)
            return None
        blob = _files.read(bin_p)
    except (OSError, ValueError):
        return None
    plan = meta.get("plan")
    return Stashed(blob, plan if isinstance(plan, dict) else {}, str(meta.get("created_at") or ""))


def drop(ctx: Ctx, fp: str) -> None:
    for p in _paths(ctx, fp):
        _files.remove(p)


def _prepare(ctx: Ctx, blob: bytes, plan: dict[str, Any]) -> Path:
    folder = ctx.paths.copies
    dst = folder / PENDING
    _files.write_private(dst, blob)
    _files.write_private(folder / PLAN, json.dumps({**plan, PREPARED_AT: ctx.clock.moment()},
                                                   ensure_ascii=False).encode("utf-8"))
    return dst


def _unprepare(ctx: Ctx) -> None:
    _files.remove(ctx.paths.copies / PENDING)
    _files.remove(ctx.paths.copies / PLAN)


def _installing(ctx: Ctx) -> bool:
    return bool(ctx.updates.install().busy)


def ready(ctx: Ctx, fp: str) -> RestoreReady:
    """Флаг «запущено», отложенная копия, занятость установщика — последняя спрашивается, только когда
    первые два пропускают (тем же порядком, что у запуска)."""
    running = ctx.live.running
    file = not running and stashed(ctx, fp) is not None
    return RestoreReady(running=running, file=file, installing=file and _installing(ctx))


def restore(ctx: Ctx, fp: str) -> None:
    if ctx.live.running:
        failed(RUNNING)
    got = stashed(ctx, fp)
    if got is None:
        failed(NO_FILE)
    if _installing(ctx):
        failed(INSTALLING)
    held = ctx.hold.get().held()
    if held is not None:
        raise ApiError("failed", asdict(held))             # отложенная копия остаётся: повторить можно
    ctx.live.running = True                                # повтор во время подготовки — «уже запущено»
    try:
        path = _prepare(ctx, got.blob, got.plan)
        try:
            ctx.host.restore(str(path))
        except HostRefused as e:
            _unprepare(ctx)
            drop(ctx, fp)
            failed(LAUNCH, **host_data(e))
    except BaseException:
        ctx.live.running = False
        _unprepare(ctx)
        raise
    drop(ctx, fp)                                          # запущено: службы остановит сценарий


def sweep(ctx: Ctx) -> None:
    """Отложенные копии, чей срок вышел, и подготовленное без запуска старше часа — прочь."""
    d = _dir(ctx)
    for meta_p in d.glob("pending-*.json") if d.exists() else ():
        fp = meta_p.stem[len("pending-"):]
        try:
            meta = json.loads(_files.read(meta_p).decode("utf-8"))
        except (OSError, ValueError):
            meta = {}
        if _expired(ctx, meta.get("at") if isinstance(meta, dict) else None):
            drop(ctx, fp)
    for orphan in d.glob("pending-*.bin") if d.exists() else ():
        if not orphan.with_suffix(".json").exists():
            _files.remove(orphan)
    if ctx.live.running:
        return
    pending = ctx.paths.copies / PENDING
    if not pending.exists():
        return
    try:
        at = json.loads(_files.read(ctx.paths.copies / PLAN).decode("utf-8")).get(PREPARED_AT)
        old = ctx.clock.now().timestamp() - ctx.clock.parse(str(at)).timestamp() > ORPHAN_S
    except (OSError, ValueError, AttributeError):
        old = (_files.age(pending, time.time()) or 0.0) > ORPHAN_S
    if old:
        _unprepare(ctx)


__all__ = ["PENDING", "PLAN", "STASH_TTL", "Stashed", "drop", "failed", "host_data", "ready", "restore", "stash",
           "stashed", "sweep"]
