"""owed.py — памятка «ответ ждёт долга»: итог env + link, который сложится, когда `gw.host` снимет долг
перевыставления обвязки, и досказ его серверу тактом.

Транзакция env + link бывает не встала только из-за обвязки: повтор при стоящем долге с неудачным перевыставлением
(`failed` с пустым `changed` — файлы стоят как в документе) или юнит ещё применяет (`retry{still_applying}`). Сервер
держит такой ответ и документ сам не повторит, если отпечатки стоящего уже равны желаемым; долг снимает такт
(`gw.host.heal`) или «🚑 Восстановить». Правду знает только шлюз — он и досказывает: памятка — поле `owed` записи
документа (`{gen, hash, link, failed, changed}`), проверка — в такте модуля, ответ — очередью канала.

Порядок ответов: досказ за прежний документ не должен уйти после ответа на новый (сервер заменил бы запись ответа
ответом на старый документ). Поэтому применение документа целиком (от снятия чужой памятки до постановки ответа) и
досказ (проверка памятки, постановка ответа, снятие памятки) идут под одним замком памяти модуля; такт его не ждёт —
документ применяется — досказ следующим тактом. Ответ ставится раньше, чем снимается памятка: отказ очереди или
обрыв между ними — следующий такт доскажет снова (сервер сольёт тот же ответ), а не потеряет досказ.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping

from awgbot.agent.gw.cfg import reply
from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.gw.cfg.reply import Outcome
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.doc import ENV_KEYS, SectionName
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.cfg")

KEY: Final = "owed"
# что из сменившегося относится к транзакции env + link (имя сервера в том же итоге — своим разделом)
_ENV_NAMES: Final = frozenset({k.lower() for k in ENV_KEYS} | {"link"})


def memo(rec: Mapping[str, object]) -> dict[str, object] | None:
    """Памятка из записи документа; нет или не по форме — `None`."""
    m = rec.get(KEY)
    if not isinstance(m, dict):
        return None
    gen, digest, changed = m.get("gen"), m.get("hash"), m.get("changed")
    if not isinstance(gen, int) or isinstance(gen, bool) or not isinstance(digest, str) or not digest \
            or not isinstance(changed, list) or not all(isinstance(c, str) for c in changed):
        return None
    return {"gen": gen, "hash": digest, "link": m.get("link") is True, "failed": m.get("failed") is True,
            "changed": list(changed)}


def _of(out: Outcome, *, link: bool, failed: bool, had: Mapping[str, object] | None) -> dict[str, object]:
    changed = [c for c in out.changed if c in _ENV_NAMES]
    if had is not None and had["hash"] == str(out.digest) and not had["failed"] and not failed:
        # тот же документ снова «ещё применяет»: что сменила первая транзакция, повтор уже не видит
        raw = had.get("changed")
        prior = [c for c in raw if isinstance(c, str)] if isinstance(raw, list) else []
        changed = prior + [c for c in changed if c not in prior]
    return {"gen": int(out.gen), "hash": str(out.digest), "link": link, "failed": failed,
            "changed": [] if failed else changed}


def drop_other(ctx: Ctx, digest: str) -> None:
    """Слово `cfg` с другим отпечатком — первым действием, до чтений хоста: прежний документ больше не текущий,
    досказывать за него нечего."""
    _drop(ctx, digest, same=False)


def drop_same(ctx: Ctx, digest: str) -> None:
    """Тот же документ отвергнут проверкой — окончательный ответ без долга: «применено» по нему досказывать нельзя."""
    _drop(ctx, digest, same=True)


def _drop(ctx: Ctx, digest: str, *, same: bool) -> None:
    m = memo(ctx.store.doc())
    if m is None or (m["hash"] == digest) != same:
        return
    with ctx.store.tx():
        rec = ctx.store.doc()
        m = memo(rec)
        if m is not None and (m["hash"] == digest) == same:
            rec.pop(KEY, None)
            ctx.store.doc_put(rec)


def decided(rec: dict[str, object], out: Outcome, link: bool) -> tuple[str, ...]:
    """Окончательный итог документа (в записи вызывающего): ждёт долга — памятка, иначе памятка этого документа
    прочь. Ответ — что сменил прошлый проход того же документа, об этом ещё не сказавший (повтор опередил такт)."""
    if out.owed:
        rec[KEY] = _of(out, link=link, failed=True, had=None)
        return ()
    m = memo(rec)
    if m is not None and m["hash"] != str(out.digest):
        return ()
    rec.pop(KEY, None)
    prior = m["changed"] if m is not None else []           # у памятки отказа перечень пуст
    return tuple(str(c) for c in prior) if isinstance(prior, list) else ()


def pending(ctx: Ctx, out: Outcome, link: bool) -> None:
    """Временный ответ «ещё применяет»: памятка без отказа. Прочие временные ответы памятку не трогают; памятку
    отказа того же документа — тоже: человеку уже сказан отказ, закрыть его должна строка досказа после отказа, а
    разделы записи остаются от окончательного ответа."""
    if not out.owed:
        return
    with ctx.store.tx():
        rec = ctx.store.doc()
        had = memo(rec)
        if had is not None and had["hash"] == str(out.digest) and had["failed"]:
            return
        rec[KEY] = _of(out, link=link, failed=False, had=had)
        ctx.store.doc_put(rec)


def tick(ctx: Ctx) -> None:
    """Шаг такта: памятка есть, долг снят — досказать. Документ сейчас применяется — следующим тактом."""
    if not ctx.memory.answering.acquire(blocking=False):
        return
    try:
        _settle(ctx)
    finally:
        ctx.memory.answering.release()


def _settle(ctx: Ctx) -> None:
    m = memo(ctx.store.doc())
    if m is None:
        return
    try:
        owed = ctx.host.owed()
    except (HostRefused, ApiError) as e:
        log.info("шлюз: долг перевыставления обвязки не узнан — ответ серверу ждёт: %s", e)
        return
    if owed:
        return
    applied: tuple[SectionName, ...] = ("env", "link") if m["link"] else ("env",)
    gen, digest = m["gen"], m["hash"]
    assert isinstance(gen, int) and isinstance(digest, str)
    if not reply.queue(ctx, reply.ack(gen, digest, applied=applied)):
        return                                            # памятка остаётся — следующий такт доскажет
    with ctx.store.tx():
        rec = ctx.store.doc()
        if memo(rec) != m:
            return
        rec.pop(KEY, None)
        secs = _sections(rec.get("sections"), applied, bool(m["failed"]))
        rec["sections"] = secs
        if not any(st == "failed" for _s, st in secs):
            rec.update({"gen": m["gen"], "hash": m["hash"], "at": str(ctx.clock.moment())})
        ctx.store.doc_put(rec)
        changed = m["changed"]
        if m["failed"]:
            ctx.events.emit(ev.evt_gateway_cfg_applied, "", {"sections": [], "notes": [{"code": "env_settled"}]})
        elif isinstance(changed, list) and reply.worth_saying(changed, ()):
            ctx.events.emit(ev.evt_gateway_cfg_applied, "", {"sections": list(changed), "notes": []})
    log.info("шлюз: долг перевыставления снят — серверу досказано «применено» по документу №%s", gen)


def _sections(raw: object, applied: tuple[str, ...], failed: bool) -> list[list[str]]:
    """Разделы записи после досказа. После отказа запись называет разделы этого документа — меняются только
    досказанные; после «ещё применяет» прочие разделы документа не разбирались — в записи только досказанные."""
    if not failed:
        return [[s, "applied"] for s in applied]
    out: list[list[str]] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, list) and len(item) == 2 and all(isinstance(x, str) for x in item):
            out.append([item[0], "applied" if item[0] in applied else item[1]])
    named = {s for s, _st in out}
    out += [[s, "applied"] for s in applied if s not in named]
    return out


__all__ = ["KEY", "decided", "drop_other", "drop_same", "memo", "pending", "tick"]
