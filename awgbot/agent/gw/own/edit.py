"""edit.py — правка своих списков одним действием: помощник правит файлы, сверка находит правку, правка уходит
серверу сейчас (сессии нет — при подключении). Бот остановился между правкой и отправкой — правка всё равно уйдёт:
сверка и отправка — часть того же действия, а не второе нажатие.

Хвост итога (`tail`) — только когда он правда: синхронизация выключена или новых правок сверка не нашла — хвоста
нет; сервер сказал, что других шлюзов нет, — тоже (сверка и отправка при этом идут: канон хранит сервер и раздаст
его шлюзу, который подключат позже); иначе — уйдёт сейчас (`online`) или при связи (`offline`). Правка прошла, а
построчный итог помощника не прочитан — `Edited.unread`: исходы годных доменов не выдумываются, но и молча не
пропадают. Списки записаны, а набор адресов сразу не наполнен (`fill_skipped`) — `Edited.unfilled`: правка не
отказ (файлы применены, серверу уходит), но и не молчаливое «добавлен».
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.agent.gw.channel.model import broken_of
from awgbot.agent.gw.own import canon, edits, status
from awgbot.agent.gw.own.ctx import Ctx
from awgbot.agent.gw.own.model import NO_HELPER, NOT_WRITTEN, Cmd, Domains, Edited, Result, Tail
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.lan.model import DomainOutcome
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.own")

JOB: Final = "job"                               # busy{why}: идёт задание помощника


def _refusal(e: HostRefused) -> ApiError:
    r = e.refusal
    if r.code == "unavailable" and r.why == "script":
        return ApiError("failed", {"why": NO_HELPER})
    if r.code == "busy":
        return ApiError("busy", {"why": JOB})
    if r.code == "failed" and r.why == "write":
        return ApiError("failed", {"why": NOT_WRITTEN, "broken": broken_of(r.detail), "detail": r.detail})
    raise e


def edit(ctx: Ctx, cmd: Cmd, domains: Domains) -> Edited:
    names = [canon.domain_of(d) for d in domains]
    go: list[str] = []
    for d in names:
        if d and d not in go:
            go.append(d)
    got: dict[str, DomainOutcome] = {}
    unread = False
    unfilled = False
    with ctx.lock:
        if go:
            try:
                ran, result = ctx.host.edit(cmd, go)
            except HostRefused as e:
                raise _refusal(e) from None
            if ran.end != "ok":
                if ran.why == "lists_busy":
                    raise ApiError("busy", {"why": JOB})
                broken = broken_of(ran.text) if ran.why in ("input_write", "write_reverted", "untouched") else ""
                raise ApiError("failed", {"why": NOT_WRITTEN, "broken": broken, "detail": ran.text})
            # списки записаны, а набор остался прежним: домен, перенесённый в туннель, ещё в наборе «напрямую», и его
            # правило стоит раньше — без признака администратор видит обычное «добавлен» при трафике мимо VPN
            unfilled = "fill_skipped" in ran.warns
            with ctx.store.tx():
                status.mark_unfilled(ctx, unfilled)      # тот же факт, что у канона: виден на панели после итога правки
            if result is not None:
                got = {str(i.domain): i.outcome for i in result.items}
            else:
                unread = True                     # правка прошла, итог по доменам не прочитан — не «изменений нет»
        changed = edits.reconcile(ctx)
    results = tuple(Result(domain=(d or str(raw))[:253], outcome=got.get(d, "not_domain") if d else "not_domain")
                    for raw, d in zip(domains, names) if not d or d in got)
    online = False
    try:
        online = bool(ctx.channel.state().online)
        if online and (changed or edits.unsent(ctx)):
            edits.push(ctx)
        standby = ctx.channel.server().standby
    except ApiError as e:
        log.warning("свои списки: канал не прочитан: %s", e)
        standby = None
    tail: Tail = ""
    if changed and standby is not False:          # сверка без VPN-транзита правок не находит
        tail = "online" if online else "offline"
    return Edited(results=results, tail=tail, unread=unread, unfilled=unfilled)


__all__ = ["edit"]
