"""sections.py — разделы документа, кроме аплинка: env + link одной транзакцией, почта, администратор, бот шлюза,
резерв и кворум.

Каждый раздел пишет свой итог в `reply.Outcome`; решение «молча или вопрос» — `decide`. Применение ходит к хосту
и в сеть — вне транзакций модуля: записи памятки и вопроса короткие, своими шагами.
"""
from __future__ import annotations

import logging
import traceback
from typing import Final, Mapping

from awgbot.agent.channels.telegram.model import TOKEN
from awgbot.agent.gw.cfg import decide, reply, standing
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.reply import Outcome
from awgbot.agent.gw.cfg.model import DocNote
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import (ENV_KEYS, BotSec, EnvPut, LinkConf, MailSec, QuorumSection,
                                          ReserveSection, SectionName)
from awgbot.agent.wire.gwchan.reasons import Reason
from awgbot.agent.gw.reserve.model import Put
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.cfg")

_RESERVE_NOTE: Final[Mapping[str, DocNote]] = {
    "up": "reserve_up", "reup": "reserve_reup", "removed": "reserve_removed", "link_failed": "reserve_link_failed",
    "probes_failed": "quorum_failed"}
_QUORUM_NOTE: Final[Mapping[str, DocNote]] = {"up": "quorum_up", "removed": "quorum_removed",
                                              "link_failed": "quorum_failed", "probes_failed": "quorum_failed"}


# ── имя сервера ──────────────────────────────────────────────────────────────
def server(ctx: Ctx, out: Outcome, name: str | None) -> str | None:
    """Имя сервера для показа; ответ — новое имя (`None` — раздела нет, прежнее остаётся)."""
    if name is None:
        return None
    out.ok("server", changed=str(ctx.store.doc().get("server") or "") != name)
    return name


# ── env + link ───────────────────────────────────────────────────────────────
def env_link(ctx: Ctx, out: Outcome, env: EnvPut, link: LinkConf | None) -> bool:
    """Строки юнита и конфиг линка — одной транзакцией `gw.host`. Ответ — идти ли дальше: временный отказ (юнит ещё
    применяет, обвязка занята, служба хоста не ответила — ничего не тронуто или строки возвращены) — ответ с
    `retry` без остальных разделов и без события: сервер повторит документ."""
    try:
        got = ctx.host.apply(env, link)
    except ApiError as e:
        if e.name == "busy":
            out.failed["env"] = reply.reason("busy", k=str(e.data.get("why") or ""))
            out.retry = True
            return False
        out.failed["env"] = reply.refused(e)
        if link is not None:
            out.failed["link"] = reply.refused(e)
        out.note("env_failed")
        return True
    except HostRefused as e:
        out.failed["env"] = reply.refused(e)
        out.retry = True
        return False
    if got.state == "retry":
        out.failed["env"] = reply.applied_why(got)
        out.retry = True
        return False
    if got.state == "ok":
        out.ok("env")
        for key in ENV_KEYS:                             # человеку — какие строки юнита сменились, а не «env»
            if key in got.changed:
                out.mark(key.lower())
        if link is not None:
            out.ok("link", changed="link" in got.changed)
        return True
    why = reply.applied_why(got)
    out.failed["env"] = why
    if link is not None:
        out.failed["link"] = why
    # человеку — что именно сервер прислал и что не применилось (как прежде), а не «окружение»
    out.note("env_failed", got.detail, tuple(str(k).lower() for k in (*ENV_KEYS, "link") if k in got.changed))
    return True


# ── почта ────────────────────────────────────────────────────────────────────
def mail_put(ctx: Ctx, sec: MailSec) -> str | None:
    """Сохранить ящик с сервера и проверить вход IMAP и SMTP. Ответ — `None`: вход вышел; иначе — что ответил
    сервер (почта всё равно сохранена). Не записалось — отказ соседа как есть."""
    ctx.mail.put(Draft(login=sec.login, password=sec.password, imap_host=sec.imap_host,
                       imap_port=Port(sec.imap_port), smtp_host=sec.smtp_host, smtp_port=Port(sec.smtp_port)))
    try:
        got = ctx.mail.check()
    except (ApiError, HostRefused) as e:                 # проверки нет — почта сохранена, вход не подтверждён
        return str(e)
    return None if got.ok else str(got.said or got.why)


def mail(ctx: Ctx, out: Outcome, sec: MailSec | None) -> None:
    if sec is None:
        decide.release(ctx, "mail", "server")             # раздела у сервера больше нет — вопрос потерял смысл
        return
    try:
        mine = prints.mail_print(standing.mail_sec(ctx.mail.secret()))
    except (ApiError, HostRefused) as e:                 # стоящее не прочитано — сравнивать не с чем
        out.failed["mail"] = reply.refused(e)
        return
    theirs = prints.mail_print(sec)
    how = decide.verdict(ctx, "mail", mine, theirs)
    if how != "ask":
        decide.release(ctx, "mail", "server")             # совпало, применяется молча или отклонено ранее
    if how == "apply":
        try:
            said = mail_put(ctx, sec)
        except (ApiError, HostRefused) as e:
            out.failed["mail"] = reply.reason("write", k=e.name if isinstance(e, ApiError) else e.refusal.why,
                                              d="" if isinstance(e, ApiError) else e.refusal.detail)
            return
        out.ok("mail", changed=True)
        if said is None:
            out.note("mail_ok")
        else:
            out.note("mail_check_failed", said)
    elif how == "same":
        out.ok("mail")
    elif how == "declined":
        out.declined["mail"] = theirs
    else:
        decide.hold(ctx, "mail", decide.mail_value(sec), mine, theirs, out.gen, out.digest)
        out.wait["mail"] = theirs


# ── администратор ────────────────────────────────────────────────────────────
def admin(ctx: Ctx, out: Outcome, entries: tuple[ident.Entry, ...] | None) -> None:
    """Совпал со стоящим — применён; от этого же серверного значения уже отказались — отклонён; иначе — вопрос
    человеку на шлюзе (и при пустом стоящем). Раздела у сервера нет — висящий вопрос потерял смысл; привязки не
    трогаются."""
    if entries is None:
        decide.release(ctx, "admin", "server")
        return
    try:
        mine = prints.admin_print(standing.admin_entries(ctx))
    except (ApiError, HostRefused) as e:
        out.failed["admin"] = reply.refused(e)
        return
    theirs = prints.admin_print(entries)
    how = decide.verdict(ctx, "admin", mine, theirs)
    if how != "ask":
        decide.release(ctx, "admin", "server")
    if how == "same":
        out.ok("admin")
    elif how == "declined":
        out.declined["admin"] = theirs
    else:
        decide.hold(ctx, "admin", decide.admin_value(entries), mine, theirs, out.gen, out.digest)
        out.wait["admin"] = theirs


# ── бот шлюза ────────────────────────────────────────────────────────────────
def bot(ctx: Ctx, out: Outcome, sec: BotSec, joining: bool) -> None:
    """Раздел `bot`: «без бота» — адаптер выключается; с токеном — тот же бот (отпечаток совпал) ничего не меняет,
    иначе проба токена и `adapter_put` (агент не перезапускается). Новый бот говорит о себе событием, кроме шлюза в
    сопряжении (новому шлюзу «бот на новом токене» ни к чему) и токена, о котором не известно, что он другой (бот
    включили мимо документа, номер тот же). Токен не встал по существу — пояснение итога `bot_failed`: бот на прежнем
    токене может быть жив и скажет об этом; Telegram не ответил — только повтор сервером."""
    _bot(ctx, out, sec, joining)
    why = out.failed.get("bot")
    if why is not None and why.c != "bot_unreachable":
        out.note("bot_failed", why.d)


def _bot(ctx: Ctx, out: Outcome, sec: BotSec, joining: bool) -> None:
    try:
        before = ctx.telegram.adapter()
    except (ApiError, HostRefused) as e:
        out.failed["bot"] = reply.refused(e)
        return
    if not sec.p:
        if not before.on:
            out.ok("bot")                                 # бота и так нет
            return
        try:
            ctx.telegram.adapter_off()
        except (ApiError, HostRefused) as e:
            out.failed["bot"] = reply.refused(e)
            return
        out.ok("bot", changed=True)
        out.switched, out.bot_memo, out.bot_set = True, None, True
        log.info("шлюз: бот шлюза выключен с сервера AWG")
        return
    theirs = prints.bot_print(sec)
    had = standing.bot_print(ctx)
    if had == theirs:
        out.ok("bot")
        return
    if not _probe(ctx, out, sec.token):
        return
    try:
        after = ctx.telegram.adapter_put(sec.token)
    except ApiError as e:
        check = str(e.data.get("check") or "")
        if e.data.get("why") == TOKEN and check == "unreachable":
            out.failed["bot"] = reply.reason("bot_unreachable")
            out.retry = True                              # Telegram не ответил — токен не проверен, сервер повторит
        elif e.data.get("why") == TOKEN:
            out.failed["bot"] = reply.reason("bot_refused", k=check)
        else:
            out.failed["bot"] = reply.refused(e)
        return
    except HostRefused as e:
        out.failed["bot"] = reply.refused(e)
        return
    out.ok("bot", changed=True)
    out.switched, out.bot_memo, out.bot_set = True, {"print": theirs, "number": int(after.number)}, True
    other = not before.on or bool(had) or (bool(before.number) and before.number != after.number)
    out.token_note = other and not joining
    log.info("шлюз: токен бота шлюза сменён с сервера AWG")


def _probe(ctx: Ctx, out: Outcome, token: str) -> bool:
    """Токен живой и того бота, что в нём назван. Бот установки не ответил — ставим без пробы: итог скажет
    `adapter_put`."""
    try:
        who = ctx.telegram.probe(token)
    except ApiError as e:
        if e.data.get("why") == TOKEN:
            out.failed["bot"] = reply.reason("bot_refused", k=str(e.data.get("check") or ""))
            return False
        return True
    except HostRefused:
        return True
    if str(who.id) != token.split(":", 1)[0]:
        out.failed["bot"] = reply.reason("bot_refused")
        return False
    return True


# ── резерв и кворум ──────────────────────────────────────────────────────────
# Оба раздела ходят к хосту, в скрипт линка и в сокеты зондов: исключение не отказа соседа (сокет, ошибка тела) не
# должно обрывать документ — env, почта и бот уже применены, и ответ серверу обязан уйти. Такой отказ — код
# «неизвестно» и строка журнала: вид исключения и место, без текста (в нём мог оказаться ключ раздела).
def reserve(ctx: Ctx, out: Outcome, sec: ReserveSection | None) -> None:
    """Постоянный линк к резерву, доля ключа переезда, состояние пересылки — молча; раздела у сервера нет — пары
    нет, линк снимается. Скрипт линка — вне транзакций (их держит `gw.reserve`)."""
    try:
        put = ctx.reserve.section_put(sec)
    except (ApiError, HostRefused) as e:
        out.failed["reserve"] = reply.refused(e)
        return
    except Exception as e:                                # noqa: BLE001 — см. выше
        out.failed["reserve"] = _unexpected("reserve", e)
        return
    _pair(out, "reserve", sec is not None, put, _RESERVE_NOTE)


def quorum(ctx: Ctx, out: Outcome, sec: QuorumSection | None) -> None:
    """Зонды к серверу и клону, состав, точка — молча; раздела нет — зонды снимаются."""
    try:
        put = ctx.reserve.quorum_put(sec)
    except (ApiError, HostRefused) as e:
        out.failed["quorum"] = reply.refused(e)
        return
    except Exception as e:                                # noqa: BLE001 — см. выше
        out.failed["quorum"] = _unexpected("quorum", e)
        return
    _pair(out, "quorum", sec is not None, put, _QUORUM_NOTE)


def _unexpected(section: SectionName, e: Exception) -> Reason:
    frames = traceback.extract_tb(e.__traceback__)
    where = f"{frames[-1].filename.rsplit('/', 1)[-1]}:{frames[-1].lineno}" if frames else ""
    log.error("шлюз: раздел %s не применён — исключение %s (%s)", section, type(e).__name__, where)
    return reply.reason("unknown", k=type(e).__name__[:64])


def _pair(out: Outcome, name: SectionName, present: bool, put: Put, notes: Mapping[str, DocNote]) -> None:
    if present:
        out.ok(name)
    if put.changed and name not in out.changed:
        out.changed.append(name)
    code = notes.get(put.note)
    if code is not None:
        out.note(code, put.detail)


__all__ = ["admin", "bot", "env_link", "mail", "mail_put", "quorum", "reserve", "server"]
