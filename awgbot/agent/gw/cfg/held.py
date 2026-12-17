"""held.py — запись «присланный и не вставший аплинк»: последний раздел `uplink` сервера, который на шлюзе не стоит.

Кладёт её документ, чья постановка не встала или не шла (обвязка занята, служба хоста не ответила, скрипт не принял,
не поднялся, откат); стирают — вставший или совпавший раздел, документ без раздела, новая команда подключения
(`serves.Past`) и такт, поставивший её сам. Такт ставит записанное, только когда стоящий аплинк мёртв
(`uplink.tick`): живой аплинк повторно трогает лишь новый документ сервера. `told` — о неудаче такта по этому
значению уже сказано событием (второй раз — строкой журнала); новое серверное значение отметку сбрасывает.
`tried` — транзакция документа шла и не встала (одна попытка на документ): документ узнаётся по отпечатку, не по
номеру; повтор того же документа (сервер шлёт документ целиком при расхождении любого раздела) получает тот же
окончательный отказ без транзакции. Отметку ставит только шедшая транзакция документа; запись того же документа без
неё отметку оставляет, другого — стирает.
Запись — секрет (закрытый ключ устройства в конфиге).
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.gw.cfg.ctx import Ctx
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.doc import Print, UplinkConf
from awgbot.agent.wire.gwchan.reasons import Reason, pack_reason, parse_reason


@dataclass(frozen=True)
class Tried:
    """Транзакция документа `digest` шла и не встала: причина, ушедшая серверу, и не вернулся ли прежний."""
    digest: str
    why: Reason
    unreverted: bool


@dataclass(frozen=True)
class Held:
    up: UplinkConf
    server: Print                                  # отпечаток присланного значения
    gen: int                                       # документ, который прислал его последним
    digest: str
    told: bool
    tried: Tried | None = None


def get(ctx: Ctx) -> Held | None:
    """Запись; нет или не по форме — `None`."""
    rec = ctx.store.held()
    conf, pub, prev = rec.get("conf"), rec.get("pubkey"), rec.get("prev_pubkey")
    server, gen, digest = rec.get("server"), rec.get("gen"), rec.get("hash")
    if not isinstance(conf, str) or not conf or not isinstance(pub, str) or not isinstance(prev, str) \
            or not isinstance(server, str) or not server or not isinstance(gen, int) or isinstance(gen, bool) \
            or not isinstance(digest, str):
        return None
    return Held(up=UplinkConf(conf=conf, pubkey=pub, prev_pubkey=prev), server=server, gen=gen, digest=digest,
                told=rec.get("told") is True, tried=_tried(rec.get("tried")))


def _tried(raw: object) -> Tried | None:
    if not isinstance(raw, dict):
        return None
    digest, why, back = raw.get("hash"), raw.get("why"), raw.get("unreverted")
    if not isinstance(digest, str) or not digest or not isinstance(why, dict) or not isinstance(back, bool):
        return None
    return Tried(digest=digest, why=parse_reason("cfg", why), unreverted=back)


def put(ctx: Ctx, want: UplinkConf, gen: int, digest: str, tried: Tried | None = None) -> None:
    """Присланное значение и документ, который его прислал; отметка `told` остаётся, только если значение то же;
    `tried` — транзакция этого документа шла (без неё прежняя отметка остаётся, только если документ тот же)."""
    server = prints.uplink_print(want)
    with ctx.store.tx():
        was = get(ctx)
        rec: dict[str, object] = {"conf": want.conf, "pubkey": want.pubkey, "prev_pubkey": want.prev_pubkey,
                                  "server": server, "gen": int(gen), "hash": str(digest)}
        if was is not None and was.server == server and was.told:
            rec["told"] = True
        mark = tried if tried is not None else \
            was.tried if was is not None and was.tried is not None and was.tried.digest == str(digest) else None
        if mark is not None:
            rec["tried"] = {"hash": mark.digest, "why": pack_reason("cfg", mark.why), "unreverted": mark.unreverted}
        ctx.store.held_put(rec)


def told(ctx: Ctx, server: Print) -> None:
    """О неудаче такта по значению `server` сказано; запись уже о другом значении (или её нет) — ничего."""
    with ctx.store.tx():
        rec = ctx.store.held()
        if rec.get("server") != server or rec.get("told") is True:
            return
        rec["told"] = True
        ctx.store.held_put(rec)


def drop(ctx: Ctx) -> None:
    """Стереть; записи нет — ничего не пишется. Пишет в транзакции вызывающего (или своей)."""
    if not ctx.store.held():
        return
    with ctx.store.tx():
        ctx.store.held_put(None)


__all__ = ["Held", "Tried", "drop", "get", "put", "told"]
