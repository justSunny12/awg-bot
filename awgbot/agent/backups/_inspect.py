"""_inspect.py — осмотр присланной копии и план восстановления для вопроса.

Принимается только шифрованная копия сервера AWG (распознаётся по содержимому, не по имени), годная
правилу приёма (`_accept`). Пара серверов мешает — отказ до чтения и расшифровки. Годная копия
откладывается под отпечатком на час (`_restore.stash`); ответ несёт план — тот же, что исполнит
слияние после остановки службы, с выпуском, на котором снята копия. Сети не ходит; к службе хоста —
за ключами текущих линков (сопоставить их с описью копии).
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import tarfile
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any, Final, Mapping, cast

from awgbot.agent.backups import _accept, _archive, _crypto, _label, _restore, plan as _plan
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups._plantypes import Plan
from awgbot.agent.backups.model import (DB_UNREADABLE, NO_PHRASE, NOT_BACKUP, OPEN, TOO_OLD, WRONG_PHRASE,
                                        Inspection, PlanLine, RestorePlan, SlotCase, SlotPlan)
from awgbot.agent.backups.store import PHRASE
from awgbot.agent.configs.model import SERVER_HOST
from awgbot.agent.kernel.conf import place
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from awgbot.proto.release import VERSION
from awgbot.proto.types import Fd

log = logging.getLogger("awgbot.agent.backups")

SUFFIXES: Final = (".tgz", ".tgz.enc", ".tar.gz", ".tar.gz.enc")
FP_LEN: Final = 12


def fingerprint(raw: bytes) -> str:
    """Отпечаток присланного файла — начало sha256: под ним копия отложена, его несёт кнопка вопроса."""
    return hashlib.sha256(raw).hexdigest()[:FP_LEN]


def _recognized(name: str, blob: bytes) -> bool:
    """Похоже на копию, хоть и не шифрованную: имя копии или метка в архиве."""
    n = (name or "").lower()
    if n.endswith(SUFFIXES) and n.startswith(("awg-bot-backup", "awg-bot-gw")):
        return True
    if blob[:2] == b"\x1f\x8b" or blob[257:262] == b"ustar":
        return _label.read(blob) is not None
    return False


def member(plain: bytes, name: str) -> bytes | None:
    try:
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:*") as tar:
            f = tar.extractfile(name)
            return f.read() if f else None
    except Exception:                                  # noqa: BLE001 — не архив, нет файла
        return None


def conf_host(raw: bytes | None) -> str:
    """Адрес сервера для пользователей из файла настроек копии; нет — пусто."""
    if raw is None:
        return ""
    from ruamel.yaml import YAML
    try:
        doc: Any = YAML(typ="safe").load(raw.decode("utf-8"))
    except Exception:                                  # noqa: BLE001 — иерархия ошибок ruamel
        return ""
    for seg in place(SERVER_HOST)[1].split("."):
        if not isinstance(doc, dict):
            return ""
        doc = doc.get(seg)
    return "" if doc is None or isinstance(doc, dict) else str(doc)


def current_pubs(ctx: Ctx) -> dict[str, tuple[str, str]]:
    """Ключи текущих линков по конфигам, которые отдала служба хоста; не отдала — пусто (сопоставление
    по ключам тогда скажет «ключи сменились», как у непрочитанного файла)."""
    slots = ctx.slots.list()
    links = [str(s.link) for s in slots]
    try:
        files = dict(_archive.host_files(ctx, links))
    except HostRefused as e:
        log.warning("осмотр копии: конфиги линков не прочитаны: %s", e)
        return {}
    return {link: _label.link_pubs(files, link) for link in links}


def _here_admins(ctx: Ctx) -> tuple[str, ...]:
    admin = ctx.identity.admin()
    return tuple(str(b.subject) for b in admin.bindings if b.provider == "telegram") if admin is not None else ()


def contract_plan(p: Plan) -> RestorePlan:
    profiles, devices = (tuple(p.replaced) + (0, 0))[:2]
    slots = [SlotPlan(slot=s.slot, case=cast(SlotCase, s.case), name=s.name[:64], label=s.label[:32],
                      link_if=s.link_if[:15]) for s in p.slots]
    return RestorePlan(line=cast(PlanLine, p.line), empty=bool(p.empty), slots=slots,
                       replaced_profiles=int(profiles), replaced_devices=int(devices), expired_now=int(p.expired_now),
                       host_copy=p.host_copy[:253], host_cur=p.host_cur[:253], first_slot_back=bool(p.first_slot_back),
                       version=p.version[:24], created_at=p.created_at[:40])


def _build_plan(ctx: Ctx, plain: bytes, label: Mapping[str, Any], db: bytes) -> Plan:
    with tempfile.TemporaryDirectory(prefix="awg-restore-plan-") as d:
        copy_db = Path(d) / "bot.db"
        fd = os.open(copy_db, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(db)
        host_cur = ctx.configs.server_host() if ctx.configs is not None else ""
        host_copy = conf_host(member(plain, place(SERVER_HOST)[0])) or str(host_cur)
        return _plan.plan(label, str(copy_db), ctx.kernel.path, pubs=current_pubs(ctx), now=ctx.clock.now(),
                          host_copy=host_copy, host_cur=str(host_cur))


def held(ctx: Ctx) -> None:
    """Пара мешает — отказ до чтения и расшифровки: `failed{why, peer, wait, busy}` как есть."""
    got = ctx.hold.get().held()
    if got is not None:
        raise ApiError("failed", asdict(got))


def inspect(ctx: Ctx, blob: Fd, filename: str) -> Inspection:
    """Файл — из дескриптора (он закрывается здесь и при отказе)."""
    with os.fdopen(blob, "rb") as f:
        held(ctx)
        raw = f.read()
    return inspect_raw(ctx, raw, filename)


def inspect_raw(ctx: Ctx, raw: bytes, filename: str) -> Inspection:
    """Осмотр байтов копии (пару проверяет вызывающий); годится — отложена под отпечатком."""
    if not raw.startswith(_crypto.MAGIC):
        _restore.failed(OPEN if _recognized(filename, raw) else NOT_BACKUP)
    try:
        mode = _crypto.mode(raw)
    except _crypto.NotCopy:
        _restore.failed(NOT_BACKUP)
    if mode != "passphrase":
        _restore.failed(TOO_OLD, version="")             # случайным ключом шифровали только копии 4.x
    phrase = ctx.store.get(PHRASE)
    if not phrase:
        _restore.failed(NO_PHRASE)
    try:
        plain = _crypto.decrypt(raw, phrase)
    except Exception:                                  # noqa: BLE001 — фраза не подходит или файл подделан
        _restore.failed(WRONG_PHRASE)
    label = _label.read(plain)
    db = member(plain, _archive.DB_NAME)
    verdict = _accept.decide(label, db_head=_label.head(db), installed=VERSION,
                             generation=lambda: int(ctx.updates.installed().generation), chat=True,
                             copy_admins=lambda: _plan.copy_admins(db) if db is not None else None,
                             here_admins=lambda: _here_admins(ctx))
    if not verdict.ok:
        log.info("копия отвергнута: %s", verdict.why)
        raise ApiError("failed", verdict.data())
    meta = cast(dict[str, Any], label)                 # правило приёма пропускает только метку
    try:
        if db is None:
            raise ValueError("в копии нет базы")
        p = _build_plan(ctx, plain, meta, db)
    except Exception as e:                             # noqa: BLE001 — база копии не читается
        log.warning("план восстановления не построен: %s", e)
        _restore.failed(DB_UNREADABLE, version=verdict.version)
    fp = fingerprint(raw)
    created_at = str(meta.get("created_at") or "")
    _restore.stash(ctx, fp, raw, p.to_dict(), created_at)
    return Inspection(fp=fp, created_at=created_at[:40], plan=contract_plan(p))


__all__ = ["conf_host", "contract_plan", "current_pubs", "fingerprint", "held", "inspect", "inspect_raw", "member"]
