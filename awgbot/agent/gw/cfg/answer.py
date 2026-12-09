"""answer.py — вопросы разделов `uplink`, `admin`, `mail` (владелец за портом `gw.ask.Asker`): что висит и ответ
человека.

Висящие считаются на лету и ничего не пишут: вопрос, потерявший смысл после ручной правки, в ответ не попадает (его
снимает такт или ближайший ответ). Ответ называет отпечаток серверного значения, которое человек видел: сервер
прислал другое — `failed{why: stale}`. Принять с сервера — применить отложенное значение (памятка «оставить своё»
стирается); оставить своё — памятка с серверным отпечатком. Серверу — ответ по разделу на документ, который
спросил. Аккаунты администратора меняет только принятый здесь ответ (чат бота шлюза или `awg-bot ask`).
"""
from __future__ import annotations

from typing import Final, Mapping, NoReturn

from awgbot.agent.gw.ask.model import (APPLYING, STALE, AdminQ, Answered, Binding, MailPart, MailQ, NotApplied,
                                       Question, UplinkQ)
from awgbot.agent.gw.cfg import decide, reply, sections, standing, uplink
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.model import Asked
from awgbot.agent.identity.model import BOUND_ELSEWHERE, BindingRef
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import MailSec
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError
from awgbot.proto.types import sys_text

_NOT_APPLIED: Final[Mapping[str, NotApplied]] = {
    "refused": "uplink_refused", "reverted": "uplink_reverted", "revert_failed": "uplink_revert_failed",
    "revert_pending": "uplink_revert_pending"}


def pending(ctx: Ctx) -> list[Question]:
    wait, pend = ctx.store.wait(), ctx.store.pending()
    out: list[Question] = []
    for section in decide.ASKED:
        w, raw = wait.get(section), pend.get(section)
        if w is None or raw is None or decide.stale(ctx, section, w):
            continue
        q = _question(ctx, section, str(w.get("server") or ""), raw)
        if q is not None:
            out.append(q)
    return out


def _question(ctx: Ctx, section: Asked, server: str, raw: object) -> Question | None:
    """Что показать: чем отличается (без значений секретов)."""
    if section == "uplink":
        up = decide.uplink_of(raw)
        if up is None:
            return None
        dev = standing.device_pub(up.conf)
        return Question(section="uplink", server_print=server,
                        uplink=UplinkQ(key_print=prints.key_fp(dev, standing.peer_pub(up.conf)), device=dev[:4]))
    if section == "admin":
        entries = decide.admin_of(raw)
        if entries is None:
            return None
        return Question(section="admin", server_print=server, admin=_difference(standing.admin_entries(ctx), entries))
    sec = decide.mail_of(raw)
    if sec is None:
        return None
    return Question(section="mail", server_print=server, mail=MailQ(parts=_mail_parts(ctx, sec)))


def _difference(mine: tuple[ident.Entry, ...], theirs: tuple[ident.Entry, ...]) -> AdminQ:
    """Какие аккаунты добавятся и какие уберутся. Номер — всегда (по нему сверяют), имя — у добавляемых, как его
    прислал сервер; у убираемых — как его знает шлюз."""
    have, want = {e["s"] for e in mine}, {e["s"] for e in theirs}
    adds = tuple(Binding(subject=e["s"], handle=e.get("h", "")) for e in theirs if e["s"] not in have)
    drops = tuple(Binding(subject=e["s"], handle=e.get("h", "")) for e in mine if e["s"] not in want)
    return AdminQ(adds=adds, drops=drops)


def _mail_parts(ctx: Ctx, sec: MailSec) -> tuple[MailPart, ...]:
    """Что именно отличается: ящик (адрес или пароль) и/или серверы IMAP/SMTP; значений в ответе нет."""
    acc = ctx.mail.secret()
    if acc is None:
        return ("box",)
    out: list[MailPart] = []
    if (acc.login, acc.password) != (sec.login, sec.password):
        out.append("box")
    if (acc.imap_host, int(acc.imap_port), acc.smtp_host, int(acc.smtp_port)) != (
            sec.imap_host, int(sec.imap_port), sec.smtp_host, int(sec.smtp_port)):
        out.append("servers")
    return tuple(out) or ("box",)


def _stale() -> NoReturn:
    raise ApiError("failed", {"why": STALE})


def answer(ctx: Ctx, section: str, server_print: str, accept: bool) -> Answered:
    if section not in decide.ASKED:
        _stale()
    name: Asked = "uplink" if section == "uplink" else "admin" if section == "admin" else "mail"
    w, raw = decide.held(ctx, name)
    if w is None or raw is None:
        _stale()
    if decide.stale(ctx, name, w):
        decide.release(ctx, name, "hand")                 # стоящее поменяли руками — вопрос снят без памятки
        _stale()
    if str(w.get("server") or "") != server_print:
        _stale()
    gen_raw, digest = w.get("gen"), str(w.get("hash") or "")
    gen = gen_raw if isinstance(gen_raw, int) and not isinstance(gen_raw, bool) else 0
    if not accept:
        with ctx.store.tx():
            decide.remember(ctx, name, server_print)
            decide.release(ctx, name, "answered")
        reply.one(ctx, gen, digest, name, declined=server_print)
        return Answered(section=name, accepted=False)
    if name == "uplink":
        return _uplink(ctx, raw, gen, digest)
    if name == "admin":
        return _admin(ctx, raw, gen, digest)
    return _mail(ctx, raw, gen, digest)


def _done(ctx: Ctx, name: Asked, gen: int, digest: str) -> None:
    with ctx.store.tx():
        decide.remember(ctx, name, "")
        decide.release(ctx, name, "answered")
    reply.one(ctx, gen, digest, name, applied=True)


def _uplink(ctx: Ctx, raw: object, gen: int, digest: str) -> Answered:
    up = decide.uplink_of(raw)
    if up is None:
        _stale()
    was = decide.uplink_pending(ctx)
    try:
        put = ctx.host.uplink_put(up)
    except ApiError as e:
        uplink.after(ctx, was)
        if e.name == "busy":                              # обвязка занята — ничего не тронуто, вопрос остаётся
            raise ApiError("busy", {"why": APPLYING}) from None
        raise
    if put.state == "applied":
        _done(ctx, "uplink", gen, digest)
        return Answered(section="uplink", accepted=True)
    if put.state != "revert_pending":
        # прежний на месте или новый стоит — вопрос отслужил; серверу — отказ с причиной, а не вернулся прежний —
        # и признаком: бот шлюза без аплинка до человека не дотянется, сказать может только сервер
        decide.release(ctx, "uplink", "answered")
        reply.one(ctx, gen, digest, "uplink", failed=reply.uplink_why(put), unreverted=put.state == "revert_failed")
    # откат отложен (доведёт такт): вернулся ли прежний, ещё не факт — вопрос остаётся (пока журнал отката стоит,
    # стоящее с ним не сравнивается), серверу ничего (у него `wait`)
    raise ApiError("failed", {"why": _NOT_APPLIED.get(put.state, "uplink_refused"), "detail": sys_text(put.detail),
                              "back_detail": sys_text(put.back_detail)})


def _admin(ctx: Ctx, raw: object, gen: int, digest: str) -> Answered:
    """Привязки Telegram администратора шлюза заменяются описателем; `cli:root` остаётся. Отказ — ничего не
    тронуто, вопрос остаётся, серверу — отказ с причиной."""
    entries = decide.admin_of(raw)
    if entries is None:
        reply.one(ctx, gen, digest, "admin", failed=reply.reason("admin_descriptor"))
        raise ApiError("failed", {"why": "admin_not_replaced"})
    refs = [BindingRef(provider="telegram", subject=e["s"], label="", handle=e.get("h", "")) for e in entries]
    try:
        ctx.identity.admin_put(refs)
    except ApiError as e:
        why = str(e.data.get("why") or e.name)
        if why == BOUND_ELSEWHERE:
            reply.one(ctx, gen, digest, "admin", failed=reply.reason("admin_bound"))
            raise ApiError("failed", {"why": "bound_elsewhere"}) from None
        reply.one(ctx, gen, digest, "admin", failed=reply.reason("unknown", k=why))
        raise ApiError("failed", {"why": "admin_not_replaced"}) from None
    _done(ctx, "admin", gen, digest)
    return Answered(section="admin", accepted=True)


def _mail(ctx: Ctx, raw: object, gen: int, digest: str) -> Answered:
    """Почта сохранена, вход не вышел — решено с пометкой (человеку у терминала — так же, как в чате)."""
    sec = decide.mail_of(raw)
    if sec is None:
        _stale()
    try:
        said = sections.mail_put(ctx, sec)
    except (ApiError, HostRefused) as e:
        detail = "" if isinstance(e, ApiError) else e.refusal.detail
        reply.one(ctx, gen, digest, "mail", failed=reply.reason("write", d=detail))
        raise ApiError("failed", {"why": "not_written", "detail": sys_text(detail)}) from None
    _done(ctx, "mail", gen, digest)
    if said is None:
        return Answered(section="mail", accepted=True)
    return Answered(section="mail", accepted=True, warn="mail_check", detail=sys_text(said))


__all__ = ["answer", "pending"]
