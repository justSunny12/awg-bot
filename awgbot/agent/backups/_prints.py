"""_prints.py — отпечатки того, что лежит в копии, и отметка «нужна копия» по их изменению.

Копия «по событию» нужна, когда изменилось то, без чего прежняя копия негодна: ключи линка слота,
устройство слота (замена), слот заведён или снят, токен бота шлюза, первый блок настроек от нового
устройства слота, порт канала конфигурации, адрес сервера, ключи пары серверов. Модуль не ждёт, что об
этом скажут: такт `backups.event` сверяет нынешние отпечатки с теми, что видел прошлый раз, и с теми,
что легли в последнюю полную копию.

Хранится (`backup_prints`): `copy` — отпечатки последней полной копии, `seen` — последние увиденные.
Пока `copy` пуст (полной копии ещё не было или её отпечатков нет — свежая установка, перенос), отметок
нет: «не знаю, что в последней копии» — не «изменилось». Изменение против `seen` — новое событие: оно
дописывается в отметку, и момент отметки сдвигается (копия — через десять минут тишины). Поле, которое
сейчас не узнать (линк не прочитан, бот ещё не назвал себя), изменением не считается и в `seen` держит
прежнее значение.
"""
from __future__ import annotations

from typing import Any, Final, Mapping

from awgbot.agent.backups._ctx import Ctx
from awgbot.agent.slots.model import Slot
from awgbot.proto.errors import ApiError

Prints = dict[str, Any]
SWITCHED: Final = "switched"               # смена ключей линка состоялась: отпечаток — нынешней пары
WHY_MAX: Final = 16                        # событий в одной отметке


def _slot(ctx: Ctx, s: Slot) -> dict[str, Any]:
    link = token = keep = ""
    try:
        lk = ctx.slots.link(s.id)
        if lk.rekey.stage == SWITCHED and lk.rekey.print:
            link = str(lk.rekey.print)
    except ApiError:
        pass
    try:
        bot = ctx.slots.bot(s.id)
        token = f"{int(bot.token)}{int(bot.off)}:{bot.identity.handle if bot.identity is not None else ''}"
    except ApiError:
        pass
    block = ctx.slots.keep_block(s.id)
    if block is not None:
        keep = str(block.device_pub)
    return {"device": int(s.device), "link": link, "token": token, "keep": keep, "name": str(s.name),
            "label": str(s.label)}


def current(ctx: Ctx) -> Prints:
    """Нынешние отпечатки."""
    slots = {str(int(s.id)): _slot(ctx, s) for s in ctx.slots.list()}
    port = ctx.slots.channel_ports().port
    host = ctx.configs.server_host() if ctx.configs is not None else ""
    return {"slots": slots, "chport": int(port) if port is not None else None, "host": str(host),
            "pair": str(ctx.pair.get().print())}


def _token_changed(old: str, new: str) -> bool:
    """Токен сменился: есть ли он и «без бота» — всегда; бот другой — когда оба имени известны."""
    if not old or not new:
        return False
    (o_flags, _, o_name), (n_flags, _, n_name) = old.partition(":"), new.partition(":")
    return o_flags != n_flags or bool(o_name and n_name and o_name != n_name)


def changes(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[dict[str, Any]]:
    """События между двумя наборами отпечатков: `{kind, slot?, name?, label?}` по порядку слотов."""
    out: list[dict[str, Any]] = []
    o_slots, n_slots = old.get("slots") or {}, new.get("slots") or {}

    def why(kind: str, n: str, rec: Mapping[str, Any]) -> dict[str, Any]:
        return {"kind": kind, "slot": int(n), "name": str(rec.get("name") or ""), "label": str(rec.get("label") or "")}

    for n in sorted(set(o_slots) | set(n_slots), key=int):
        was, now = o_slots.get(n), n_slots.get(n)
        if was is None and now is not None:
            out.append(why("assign", n, now))
            continue
        if now is None and was is not None:
            out.append(why("remove", n, was))
            continue
        if was is None or now is None:
            continue
        if was.get("device") != now.get("device"):
            out.append(why("replace", n, now))
        if now.get("link") and was.get("link") and now["link"] != was["link"]:
            out.append(why("rekey", n, now))
        if _token_changed(str(was.get("token") or ""), str(now.get("token") or "")):
            out.append(why("token", n, now))
        if now.get("keep") and was.get("keep") and now["keep"] != was["keep"]:
            out.append(why("keep", n, now))
    if old.get("chport") is not None and new.get("chport") is not None and old["chport"] != new["chport"]:
        out.append({"kind": "chport"})
    if old.get("host") != new.get("host"):
        out.append({"kind": "host"})
    if old.get("pair") != new.get("pair"):
        out.append({"kind": "reserve"})
    return out


def settled(old: Mapping[str, Any], new: Mapping[str, Any]) -> Prints:
    """Что держать в `seen`: нынешние отпечатки, где поле не узнать — прежнее значение."""
    out: Prints = {**new, "slots": {}}
    o_slots = old.get("slots") or {}
    for n, rec in (new.get("slots") or {}).items():
        prev = o_slots.get(n) or {}
        out["slots"][n] = {k: (v if v not in ("", None) else prev.get(k, v)) for k, v in rec.items()}
    if new.get("chport") is None and old.get("chport") is not None:
        out["chport"] = old["chport"]
    return out


__all__ = ["Prints", "WHY_MAX", "changes", "current", "settled"]
