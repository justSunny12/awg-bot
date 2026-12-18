"""sections.py — разделы документа, кроме аплинка: env + link одной транзакцией, наблюдение, администратор.

Каждый раздел пишет свой итог в `reply.Outcome`; все — молча: источник желаемого — сервер. Применение ходит к
хосту и в сеть — вне транзакций модуля.
"""

from __future__ import annotations

import json

from awgbot.agent.gw.cfg import reply, standing
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.reply import Outcome

from awgbot.agent.identity.model import BOUND_ELSEWHERE, BindingRef
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.settings.model import Held, Key
from awgbot.agent.wire import ident
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import ENV_KEYS, EnvPut, LinkConf, WatchPut, WatchValue
from awgbot.proto.errors import ApiError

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


__all__ = ["admin", "env_link", "server", "watch"]
