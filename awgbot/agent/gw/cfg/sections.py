"""sections.py — разделы документа, кроме аплинка: env + link одной транзакцией, почта, наблюдение, администратор,
бот шлюза.

Каждый раздел пишет свой итог в `reply.Outcome`; все — молча: источник желаемого — сервер. Применение ходит к
хосту и в сеть — вне транзакций модуля.
"""
from __future__ import annotations

import json
import logging

from awgbot.agent.channels.telegram.model import TOKEN
from awgbot.agent.gw.cfg import reply, standing
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.reply import Outcome

from awgbot.agent.identity.model import BOUND_ELSEWHERE, BindingRef
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.settings.model import Held, Key
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import ENV_KEYS, BotSec, EnvPut, LinkConf, MailNone, MailSec, WatchPut, WatchValue
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

log = logging.getLogger("awgbot.agent.gw.cfg")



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
    `retry` без остальных разделов и без события: сервер повторит документ. Отказ по существу, после которого откат
    не вернул прежнее, — `Outcome.unreverted` и пояснение `env_unreverted` вместо `env_failed`."""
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
        out.note("env_failed", why=out.failed["env"])
        return True
    except HostRefused as e:
        out.failed["env"] = reply.refused(e)
        out.retry = True
        return False
    if got.state == "retry":
        out.failed["env"] = reply.applied_why(got)
        out.retry = True
        if got.why == "still_applying":
            # файлы записаны, обвязка ещё работает, долг стоит: документ может и не прийти снова (отпечатки уже
            # равны желаемым) — окончательный ответ доскажет такт, когда долг снят
            out.owed = True
            _marks(out, got.changed)
            if link is not None and "link" in got.changed:
                out.mark("link")
        return False
    if got.state == "ok":
        out.ok("env")
        _marks(out, got.changed)
        if link is not None:
            out.ok("link", changed="link" in got.changed)
        return True
    why = reply.applied_why(got)
    out.failed["env"] = why
    # менять было нечего (повтор при долге): файлы стоят как в документе, не прошла обвязка — её перевыставит такт
    # или «🚑 Восстановить», и тогда «применено» доскажет такт
    out.owed = not got.changed
    if link is not None and not got.changed:
        out.ok("link")                                   # менять было нечего: линк стоит как в документе
    elif link is not None:
        out.failed["link"] = why
    out.unreverted = [s for s in reply.unreverted(got) if s in out.failed]
    if out.unreverted:
        # откат не вернул прежнее: «вернул прежнюю» было бы неправдой — человеку и серверу названо, что осталось новым
        out.note("env_unreverted", got.detail, tuple(out.unreverted), why)
        return True
    # человеку — что именно сервер прислал и что не применилось (как прежде), а не «окружение»
    out.note("env_failed", got.detail, tuple(str(k).lower() for k in (*ENV_KEYS, "link") if k in got.changed), why)
    return True


def _marks(out: Outcome, changed: tuple[str, ...]) -> None:
    for key in ENV_KEYS:                                 # человеку — какие строки юнита сменились, а не «env»
        if key in changed:
            out.mark(key.lower())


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


def mail(ctx: Ctx, out: Outcome, sec: MailSec | MailNone | None) -> None:
    """Раздел `mail` — молча: ящик сервера ставится вместо своего (вход проверяется, итог — пояснением
    `mail_ok` / `mail_check_failed`); «ящика нет» снимает ящик шлюза (пояснение `mail_gone`); совпало — ничего.
    Раздела нет (сервер не прочитал свой ящик) — ящик шлюза не трогается. Стоящее не прочитано — отказ раздела,
    ничего не тронуто."""
    if sec is None:
        return
    try:
        mine = prints.mail_print(standing.mail_sec(ctx.mail.secret()))
    except (ApiError, HostRefused) as e:                 # стоящее не прочитано — сравнивать не с чем
        out.failed["mail"] = reply.refused(e)
        return
    if mine == prints.mail_print(sec):
        out.ok("mail")
        return
    try:
        if isinstance(sec, MailNone):
            ctx.mail.forget()
            said: str | None = None
        else:
            said = mail_put(ctx, sec)
    except (ApiError, HostRefused) as e:
        out.failed["mail"] = reply.reason("write", k=e.name if isinstance(e, ApiError) else e.refusal.why,
                                          d="" if isinstance(e, ApiError) else e.refusal.detail)
        return
    out.ok("mail", changed=True)
    if isinstance(sec, MailNone):
        out.note("mail_gone")
    elif said is None:
        out.note("mail_ok")
    else:
        out.note("mail_check_failed", said)


# ── наблюдение ───────────────────────────────────────────────────────────────
def watch(ctx: Ctx, out: Outcome, sec: WatchPut | None) -> None:
    """Раздел `watch` — молча: значения сервера ложатся в настройки шлюза (`settings.fed_put`, только
    расходящиеся со стоящим, всё или ничего); модули шлюза читают прежние ключи, перезапуск не нужен. Значение
    не принято объявлением ключа на шлюзе — отказ `watch_value` с ключом, файл не записан — `write`: ничего не
    записано. Раздела нет — настройки не трогаются."""
    if sec is None:
        return
    try:
        now = standing.watch(ctx)
    except (ApiError, HostRefused) as e:
        out.failed["watch"] = reply.refused(e)
        return
    items = [Held(key=Key(k), value=json.dumps(v, ensure_ascii=False)) for k, v in sec.items()
             if not _same(now.get(k), v)]
    if not items:
        out.ok("watch")
        return
    try:
        got = ctx.settings.fed_put(items)
    except (ApiError, HostRefused) as e:
        out.failed["watch"] = reply.refused(e)
        return
    if got.failed:
        out.failed["watch"] = reply.reason("write" if got.why == "write" else "watch_value", k=got.failed)
        return
    out.ok("watch", changed=True)


def _same(a: object, b: WatchValue) -> bool:
    """Значения равны и одного вида: тумблер `true` и число 1 — разное."""
    return type(a) is type(b) and a == b


# ── администратор ────────────────────────────────────────────────────────────
def admin(ctx: Ctx, out: Outcome, entries: tuple[ident.Entry, ...] | None) -> None:
    """Раздел `admin` — молча: совпал со стоящим — применён; иначе привязки Telegram администратора заменяются
    описателем сервера (`identity.admin_put`; `cli:root` остаётся) — и при пустом стоящем, и при пустом описателе.
    Привязка у другого участника — отказ `admin_bound`, прочий отказ — `unknown` с кодом: привязки не тронуты,
    повтор — новым документом. Раздела у сервера нет — привязки не трогаются."""
    if entries is None:
        return
    try:
        mine = prints.admin_print(standing.admin_entries(ctx))
    except (ApiError, HostRefused) as e:
        out.failed["admin"] = reply.refused(e)
        return
    if mine == prints.admin_print(entries):
        out.ok("admin")
        return
    refs = [BindingRef(provider="telegram", subject=e["s"], label="", handle=e.get("h", "")) for e in entries]
    try:
        ctx.identity.admin_put(refs)
    except ApiError as e:
        why = str(e.data.get("why") or e.name)
        out.failed["admin"] = reply.reason("admin_bound") if why == BOUND_ELSEWHERE else reply.reason("unknown", k=why)
        return
    out.ok("admin", changed=True)


# ── бот шлюза ────────────────────────────────────────────────────────────────
def bot(ctx: Ctx, out: Outcome, sec: BotSec, joining: bool) -> None:
    """Раздел `bot` (токен): тот же бот (отпечаток совпал) ничего не меняет, иначе проба токена и `adapter_lay`
    (агент не перезапускается, слова бота не ждём: итог скажет бот, когда бы ни заговорил). Новый бот говорит
    о себе событием после итога «принят» (такт `tick`), кроме шлюза в сопряжении (новому шлюзу «бот на новом
    токене» ни к чему) и токена, о котором не известно, что он другой (бот включили мимо документа, номер тот же).
    Раздел не встал — пояснение итога `bot_failed`: бот на прежнем токене может быть жив и скажет об этом."""
    _bot(ctx, out, sec, joining)
    why = out.failed.get("bot")
    if why is not None:
        out.note("bot_failed", why.d, why=why)


def _bot(ctx: Ctx, out: Outcome, sec: BotSec, joining: bool) -> None:
    try:
        before = ctx.telegram.adapter()
    except (ApiError, HostRefused) as e:
        out.failed["bot"] = reply.refused(e)
        return
    theirs = prints.bot_print(sec)
    had = standing.bot_print(ctx)
    if had == theirs:
        out.ok("bot")
        return
    if before.refused and standing.bot_memo(ctx)[0] == theirs:
        # мессенджер этот токен уже не принял: заново не ставим — сервер держит отказ на этом отпечатке документа
        out.failed["bot"] = reply.reason("bot_refused", k="refused")
        return
    if not _probe(ctx, out, sec.token):
        return
    try:
        after = ctx.telegram.adapter_lay(sec.token)
    except ApiError as e:
        if e.data.get("why") == TOKEN:
            out.failed["bot"] = reply.reason("bot_refused", k=str(e.data.get("check") or ""))
        else:
            out.failed["bot"] = reply.refused(e)
        return
    except HostRefused as e:
        out.failed["bot"] = reply.refused(e)
        return
    out.ok("bot", changed=True)
    # отметка «не принят»: стоит не положенный бот (прежний или никакого) — о новом сказать после итога, даже если
    # вернувшийся прежний ещё не назвал своего номера
    other = (before.refused or not before.on or bool(had)
             or (bool(before.number) and before.number != after.number))
    memo: dict[str, object] = {"print": theirs, "number": int(after.number)}
    if other and not joining:
        memo["tell"] = True                              # событие о новом боте — после итога «принят»
    out.switched, out.bot_memo = True, memo
    log.info("шлюз: токен бота шлюза положен с сервера AWG — итог скажет бот")


def told(ctx: Ctx) -> None:
    """Такт: положенный токен ждёт события о новом боте (памятка `tell`) — итог «принят» (адаптер включён, итога
    больше не ждёт, мессенджер не отказал, номер тот же) говорит событием `evt_gateway_bot_token_switched` (второе не
    выпускается, пока отметка `token_note` стоит); «не принят» или бот сменён мимо документа — памятка прочь молча;
    итога ещё нет — ждать. Известное окно: новая постановка между чтением адаптера и транзакцией (микросекунды) —
    её памятка сверяется с итогом прежней и снимается молча, событие о новом боте не выходит."""
    if not standing.bot_memo(ctx)[2]:
        return
    a = ctx.telegram.adapter()
    if a.on and a.waiting and not a.refused:
        return
    with ctx.store.tx():
        rec = ctx.store.doc()
        memo = rec.get("bot")
        if not isinstance(memo, dict) or memo.get("tell") is not True:
            return
        accepted = a.on and not a.refused and memo.get("number") == a.number
        rec["bot"] = {k: v for k, v in memo.items() if k != "tell"}
        ctx.store.doc_put(rec)
        if accepted and not ctx.store.token_note():
            ctx.store.token_note_put(True)
            ctx.events.emit(ev.evt_gateway_bot_token_switched)
    log.info("шлюз: итог токена бота шлюза — %s", "принят" if accepted else "не принят")


def _probe(ctx: Ctx, out: Outcome, token: str) -> bool:
    """Токен живой и того бота, что в нём назван. Бот установки не ответил — ставим без пробы: итог скажет бот
    на новом токене."""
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


__all__ = ["admin", "bot", "env_link", "mail", "mail_put", "server", "told"]
