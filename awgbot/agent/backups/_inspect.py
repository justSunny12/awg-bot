"""_inspect.py — осмотр присланной копии и план восстановления для вопроса.

Принимается только шифрованная копия сервера AWG (распознаётся по содержимому, не по имени), годная
правилу приёма (`_accept`). Расшифровывается фразой, названной вызовом (терминал нового сервера знает
фразу, а база — нет; фраза базы при этом не трогается), не названа — фразой базы. Из чата или с
терминала — решает актор вызова: у терминала (`cli:`) правило приёма не сверяет администратора копии.
Годная копия откладывается под отпечатком на час (`_restore.stash`); ответ несёт план — тот же, что
исполнит слияние после остановки службы, с выпуском, на котором снята копия, — по базе копии, доведённой шагами
схемы, как у слияния. В сеть не ходит. Ключи текущих линков — отпечатками пар одним чтением линков слотов
(`slots.links`): к службе хоста оно ходит только открытыми чтениями (конфиги AWG без ключей, пиры ядра, открытый
ключ конфига линка); набор `backup` и чтения с закрытыми ключами осмотр не трогает.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Final, Mapping, cast

from awgbot.agent.backups import _accept, _archive, _crypto, _label, _restore, merging, plan as _plan
from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.backups._plantypes import Plan
from awgbot.agent.backups.model import (COPY_IN_MAX, DB_UNREADABLE, NO_PHRASE, OPEN, PREPARED, TOO_BIG, TOO_OLD,
                                        WRONG_PHRASE, Inspection, PlanLine, NEWER, RestorePlan, SlotCase, SlotPlan)
from awgbot.agent.backups.store import PHRASE
from awgbot.agent.configs.model import SERVER_HOST
from awgbot.agent.kernel.conf import place
from awgbot.proto.errors import ApiError
from awgbot.proto.types import VERSION_MAX, Fd, Fingerprint

log = logging.getLogger("awgbot.agent.backups")

FP_LEN: Final = 12


def fingerprint(raw: bytes) -> str:
    """Отпечаток присланного файла — начало sha256: под ним копия отложена, его несёт кнопка вопроса."""
    return hashlib.sha256(raw).hexdigest()[:FP_LEN]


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


def current_prints(ctx: Ctx) -> dict[str, str]:
    """Отпечатки нынешних пар ключей текущих линков — чтением слотов (`Link.keys_print`); линк не прочитан — пусто:
    план скажет «ключи не прочитаны», а не «сменились»."""
    try:
        return {str(ln.iface): str(ln.keys_print) for ln in ctx.slots.links()}
    except ApiError as e:
        log.info("осмотр копии: линки слотов не прочитаны: %s", e.data.get("why") or e.name)
        return {str(s.link): "" for s in ctx.slots.list()}


def contract_plan(p: Plan) -> RestorePlan:
    profiles, devices = (tuple(p.replaced) + (0, 0))[:2]
    slots = [SlotPlan(slot=s.slot, case=cast(SlotCase, s.case), name=s.name[:64], label=s.label[:32],
                      link_if=s.link_if[:15]) for s in p.slots]
    return RestorePlan(line=cast(PlanLine, p.line), empty=bool(p.empty), slots=slots,
                       replaced_profiles=int(profiles), replaced_devices=int(devices), expired_now=int(p.expired_now),
                       host_copy=p.host_copy[:253], host_cur=p.host_cur[:253], first_slot_back=bool(p.first_slot_back),
                       version=p.version[:VERSION_MAX], created_at=p.created_at[:40])


def _build_plan(ctx: Ctx, plain: bytes, label: Mapping[str, Any], db: bytes) -> Plan:
    # открытая база копии — в каталоге отложенных копий (0700) под уборкой такта `backups.sweep`, а не в общем
    # `/tmp`: процесс, убитый посреди осмотра, не оставит её там до чистки `/tmp`
    with tempfile.TemporaryDirectory(prefix=_restore.PLAN_DIR, dir=_restore.plan_dir(ctx)) as d:
        # шаги схемы — те же, что у слияния: план судит базу копии такой, какой её сольют
        copy_db = merging.stepped_db(db, Path(d), schema=ctx.schema)
        host_cur = ctx.configs.server_host() if ctx.configs is not None else ""
        host_copy = conf_host(member(plain, place(SERVER_HOST)[0])) or str(host_cur)
        prints = current_prints(ctx)
        p = _plan.plan(label, str(copy_db), ctx.kernel.path, prints=prints, now=ctx.clock.now(),
                       host_copy=host_copy, host_cur=str(host_cur))
        p.prints = dict(prints)                        # слияние вне процесса агента построит план по ним же
        return p


TERMINAL: Final = "cli:"                 # актор терминала хоста


def from_chat(ctx: Ctx) -> bool:
    """Зовёт не терминал хоста. Вызов внутри процесса (копия через шлюз) — из чата, как и прежде."""
    return not (ctx.actor() or "").startswith(TERMINAL)


def inspect(ctx: Ctx, blob: Fd, filename: str, phrase: str | None = None) -> Inspection:
    """Файл — из дескриптора (он закрывается здесь и при отказе). Сначала заголовок: не копия —
    отказ без чтения остального; затем не больше `COPY_IN_MAX` (сверх — `too_big`): дескриптор
    называет вызывающий, и файл на гигабайты в память не берётся."""
    since = _restore.begun(ctx)
    with os.fdopen(blob, "rb") as f:
        raw = f.read(_crypto.HEAD)
        if len(raw) == _crypto.HEAD:
            _mode_of(raw)
            raw += f.read(COPY_IN_MAX + 1 - len(raw))
    if len(raw) > COPY_IN_MAX:
        _restore.failed(TOO_BIG)
    return inspect_raw(ctx, raw, filename, phrase=phrase, chat=from_chat(ctx), since=since)


def _mode_of(raw: bytes) -> None:
    """Годен ли режим файла к осмотру: не копия — `open`; приготовленная модулем к восстановлению — своя
    причина; другой режим бывал только у копий до 5.0.0."""
    try:
        mode = _crypto.mode(raw)
    except _crypto.NotCopy:
        _restore.failed(OPEN)
    if _crypto.sealed(raw):
        _restore.failed(PREPARED)
    if mode != "passphrase":
        _restore.failed(TOO_OLD, version="")


def inspect_raw(ctx: Ctx, raw: bytes, filename: str, *, phrase: str | None = None, chat: bool = True,
                since: int | None = None) -> Inspection:
    """Осмотр байтов копии под замком осмотров (`Live.inspecting`); `since` — отметка начала осмотра
    (`_restore.begun`), не названа — сейчас, до ожидания замка."""
    since = _restore.begun(ctx) if since is None else since
    with ctx.live.inspecting:
        return inspect_locked(ctx, raw, filename, phrase=phrase, chat=chat, since=since)


def inspect_locked(ctx: Ctx, raw: bytes, filename: str, *, phrase: str | None = None,
                   chat: bool = True, since: int | None = None) -> Inspection:
    """Осмотр байтов копии; годится — отложена под отпечатком. Замок осмотров держит вызывающий;
    `since` — отметка начала осмотра, не названа — сейчас.

    «Не копия» — двумя кодами по тому, где файл споткнулся: `open` — файл не зашифрован как копия (нет
    заголовка шифрованной копии: открытый архив, мусор, пустой файл); `not_backup` —
    расшифрован своей фразой, а внутри не копия сервера AWG (нет метки, база не 5.x)."""
    since = _restore.begun(ctx) if since is None else since
    _mode_of(raw)
    if phrase is None:
        key = ctx.store.get(PHRASE)
        if not key:
            _restore.failed(NO_PHRASE)
    else:
        key = _crypto.normalized(phrase)
        if not key:                                    # названа, а пуста: «не задана» тут не бывает
            _restore.failed(WRONG_PHRASE)
    try:
        plain = _crypto.decrypt(raw, key)
    except Exception:                                  # noqa: BLE001 — фраза не подходит или файл подделан
        _restore.failed(WRONG_PHRASE)
    label = _label.read(plain)
    db = member(plain, _archive.DB_NAME)
    verdict = _accept.decide(label, db_head=_label.head(db), installed=ctx.updates.installed().version,
                             generation=lambda: int(ctx.updates.installed().generation), chat=chat,
                             copy_admins=lambda: _label.label_admins(label) if label else None,
                             here_admins=lambda: _label.admins(ctx))
    if not verdict.ok:
        log.info("копия отвергнута: %s", verdict.why)
        data = {"why": verdict.why, "version": verdict.version}      # выпуск копии, пусто — не назван
        if verdict.why == NEWER:
            data["installed"] = verdict.installed
        raise ApiError("failed", data)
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
    _restore.stash(ctx, fp, plain, p.to_dict(), created_at, since=since)
    return Inspection(fp=Fingerprint(fp), created_at=created_at[:40], plan=contract_plan(p))


__all__ = ["TERMINAL", "conf_host", "contract_plan", "current_prints", "fingerprint", "from_chat", "inspect",
           "inspect_locked", "inspect_raw", "member"]
