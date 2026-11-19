"""remove.py — линк уходящего слота (снятие, хвост ухода записи устройства).

Линк обвязки (линк первого слота) остаётся на хосте на новых ключах (`slot_reset`): прежнее устройство от него
отрезано, а обвязка маршрутизации держит его имя. Прочие линки снимаются целиком (`slot_rollback`: интерфейс,
юнит, конфиги обеих сторон; идемпотентно). Подсетей соседей уходящему линку не нужно. Отказ службы хоста или
исполнителя — `HostRefused` общей формы: зовущий решает, оставить ли слот (снятие) или повторить тактом (хвост).
"""
from __future__ import annotations

from typing import cast

from awgbot.agent.slots._ctx import Ctx
from awgbot.agent.slots._host import ran_refused
from awgbot.agent.slots.link.slotlink import slot_link
from awgbot.core.model import Ran


def drop(ctx: Ctx, slot: int, link_if: str, port: int, cidr: str, first: bool) -> None:
    link = slot_link(ctx, slot, link_if, port, cidr)
    if first:
        ran = ctx.host.slot_reset(link)
        if ran.end != "ok":
            raise ran_refused("link.slot_reset", cast("Ran[object]", ran))
        return
    out = ctx.host.slot_rollback(link)
    if out.end != "ok":
        raise ran_refused("link.slot_rollback", cast("Ran[object]", out))


__all__ = ["drop"]
