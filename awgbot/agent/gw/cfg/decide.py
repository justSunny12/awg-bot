"""decide.py — «молча или вопрос» для разделов, которые стоят и на шлюзе (почта, администратор, аплинк): памятка
«оставить своё», висящий вопрос и его снятие.

Правило: стоящее — заглушка (ящик не задан, аплинка нет) или совпадает с серверным — применяется молча; стоящее
своё и отличается — вопрос человеку; «оставить своё» запоминается по отпечатку серверного значения: тот же
отпечаток не спрашивается снова, новое — новый вопрос. Признака «своё / с сервера» нет, и «сервер всегда прав» —
тоже. У администратора заглушки нет: молча он не меняется никогда, и пустое стоящее (привязок Telegram нет) — ровно
опасный случай: первая привязка вместе с ботом с сервера отдала бы панель шлюза и его SSH-доступ взломанному
серверу.

Вопрос вешает поток канала (применение документа), снимает — ответ человека, такт или следующий документ: каждый
путь, которым вопрос перестаёт висеть, идёт через `release` — значение, отпечатки и событие «снят» одной записью.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Final, Literal, Mapping

from awgbot.agent.gw.ask.model import CloseHow
from awgbot.agent.gw.cfg import standing
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.model import Asked
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan import check
from awgbot.agent.wire.gwchan.doc import MailSec, Print, UplinkConf
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.cfg")

Verdict = Literal["apply", "same", "declined", "ask"]
ASKED: tuple[Asked, ...] = ("uplink", "admin", "mail")
# отметка вопроса об аплинке «стоящее перечитать»: откат исполнен (или прежний не вернулся), а стоящее тогда не
# прочиталось — отпечаток при вопросе уже не тот, с чем сравнивать; перечитывает такт. Откат, который ещё впереди,
# отметкой не держится — это факт `gw.host.uplink_pending()`
BACK: Final = "back"


def verdict(ctx: Ctx, section: Asked, mine: Print, server: Print) -> Verdict:
    """Что делать с разделом: молча применить (заглушка), ничего (то же), отклонить (от этого серверного значения
    уже отказались) или спросить. У `admin` заглушки нет."""
    if not mine and section != "admin":
        return "apply"
    if mine == server:
        return "same"
    if ctx.store.declined().get(section) == server:
        return "declined"
    return "ask"


# ── значение висящего вопроса (секрет) ──────────────────────────────────────
def mail_value(sec: MailSec) -> dict[str, Json]:
    return {k: v for k, v in dataclasses.asdict(sec).items()}


def mail_of(raw: object) -> MailSec | None:
    try:
        return check.check_mail(raw if isinstance(raw, dict) else None)
    except check.CfgRefused:
        return None


def uplink_value(up: UplinkConf) -> dict[str, Json]:
    return {"conf": up.conf, "pubkey": up.pubkey, "prev_pubkey": up.prev_pubkey}


def uplink_of(raw: object) -> UplinkConf | None:
    if not isinstance(raw, dict):
        return None
    conf, pub, prev = raw.get("conf"), raw.get("pubkey"), raw.get("prev_pubkey")
    if not isinstance(conf, str) or not conf or not isinstance(pub, str) or not isinstance(prev, str):
        return None
    return UplinkConf(conf=conf, pubkey=pub, prev_pubkey=prev)


def admin_value(entries: tuple[ident.Entry, ...]) -> list[Json]:
    return [dict(e) for e in entries]


def admin_of(raw: object) -> tuple[ident.Entry, ...] | None:
    try:
        return check.check_admin(raw if isinstance(raw, list) else None)
    except check.CfgRefused:
        return None


# ── висящий вопрос ──────────────────────────────────────────────────────────
def held(ctx: Ctx, section: Asked) -> tuple[dict[str, object] | None, object]:
    """Что ждёт человека по разделу: отпечатки и документ (`None` — вопроса нет) и присланное значение."""
    return ctx.store.wait().get(section), ctx.store.pending().get(section)


def hold(ctx: Ctx, section: Asked, value: Json, mine: Print, server: Print, gen: int, digest: str, *,
         force: bool = False) -> bool:
    """Вопрос повис: значение — в `pending`, отпечатки и документ — в `wait` (отметка `BACK` прежнего вопроса —
    прочь: отпечаток стоящего прочитан заново); новое серверное значение заменяет прежний вопрос. Событие «вопрос
    ждёт» — тем же шагом, когда вопрос новый (или отпечаток сервера другой) либо `force`. Ответ — выпущено ли
    событие."""
    with ctx.store.tx():
        pend, wait = ctx.store.pending(), ctx.store.wait()
        was = wait.get(section)
        pend[section] = value
        wait[section] = {"mine": mine, "server": server, "gen": int(gen), "hash": str(digest)}
        ctx.store.pending_put(pend)
        ctx.store.wait_put(wait)
        new = force or was is None or was.get("server") != server
        if new:
            ctx.ask.asked(section)
    return new


def release(ctx: Ctx, section: Asked, how: CloseHow) -> bool:
    """Снять вопрос: значение и отпечатки раздела стираются, событие «снят» — тем же шагом. Вопроса не было —
    ничего не пишется. Ответ — был ли вопрос."""
    if section not in ctx.store.wait() and section not in ctx.store.pending():
        return False
    with ctx.store.tx():
        pend, wait = ctx.store.pending(), ctx.store.wait()
        if section not in wait and section not in pend:
            return False
        pend.pop(section, None)
        wait.pop(section, None)
        ctx.store.pending_put(pend)
        ctx.store.wait_put(wait)
        ctx.ask.closed(section, how)
    return True


def remember(ctx: Ctx, section: Asked, server: Print) -> None:
    """Памятка «оставить своё» раздела: отпечаток серверного значения либо пусто — прочь. Пишет в транзакции
    вызывающего (или своей)."""
    memo = ctx.store.declined()
    if memo.get(section, "") == server:
        return
    if server:
        memo[section] = server
    else:
        memo.pop(section, None)
    with ctx.store.tx():
        ctx.store.declined_put(memo)


def stale(ctx: Ctx, section: Asked, wait: Mapping[str, object] | None) -> bool:
    """Стоящее поменяли руками, пока вопрос висел: отпечаток стоящего не тот, что при вопросе. Стоящее не
    прочиталось, у аплинка журнал отката стоит (на диске может быть ещё новый конфиг; факт не узнан — так же) или
    отпечаток ждёт перечитывания (`BACK`) — «не знаю»: вопрос не снимается."""
    if not wait or wait.get(BACK):
        return False
    if section == "uplink" and uplink_pending(ctx):
        return False
    try:
        mine = standing.mine(ctx, section)
    except (HostRefused, ApiError) as e:
        log.debug("шлюз: стоящее раздела %s не прочитано: %s", section, e)
        return False
    return mine != str(wait.get("mine") or "")


def uplink_pending(ctx: Ctx) -> bool:
    """Журнал отката аплинка стоит (`gw.host.uplink_pending()`); не узнать — «стоит»: сравнивать стоящее нельзя."""
    try:
        return ctx.host.uplink_pending()
    except (HostRefused, ApiError) as e:
        log.debug("шлюз: журнал транзакции аплинка не прочитан: %s", e)
        return True


def uplink_after(ctx: Ctx, mine: Print | None, server: Print = "") -> None:
    """Вопрос об аплинке после исполненного отката или транзакции, не вернувшей прежний: `mine` — отпечаток
    стоящего теперь (человек решает заново о нём, отметка прочь); `None` — стоящее не прочиталось — отметка `BACK`
    («перечитать»). `server` — только вопрос о том же значении сервера (пусто — любой). Вопроса нет — ничего не
    пишется; событий нет: вопрос тот же."""
    with ctx.store.tx():
        wait = ctx.store.wait()
        w = wait.get("uplink")
        if w is None or (server and str(w.get("server") or "") != server):
            return
        w = dict(w)
        if mine is None:
            w[BACK] = "reread"
        else:
            w["mine"] = mine
            w.pop(BACK, None)
        wait["uplink"] = w
        ctx.store.wait_put(wait)


def drop_stale(ctx: Ctx) -> list[Asked]:
    """Снять вопросы, потерявшие смысл после ручной правки; ответ — снятые разделы."""
    out: list[Asked] = []
    for section in ASKED:
        if stale(ctx, section, ctx.store.wait().get(section)) and release(ctx, section, "hand"):
            out.append(section)
    return out


__all__ = ["ASKED", "BACK", "Verdict", "admin_of", "admin_value", "drop_stale", "held", "hold", "mail_of", "mail_value",
           "release", "remember", "stale", "uplink_after", "uplink_of", "uplink_pending", "uplink_value", "verdict"]
