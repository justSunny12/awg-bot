"""rsvzonenet.py — интерфейсы внутри гостевой зоны резерва глазами агента:
счётчики пиров клона или стороны линка слота (`zone.iface_show`) и снятие
стороны линка слота (`zone.link_del`).

В пространство зоны входит служба хоста (имя пространства — её константа);
отсюда ей идёт только имя интерфейса. Отказ — `rsvzone.ZoneError` словами, с
именем и причиной отказа (`code`, `why`): по счётчикам решается живость шлюза
и учёт трафика, и вызывающий обязан отличить «не прочитан» от нуля — нулём
отказ здесь не становится никогда. Гостевой экземпляр службу хоста не
спрашивает — отказ до обращения.
"""
from __future__ import annotations

from awgbot.common import config
from awgbot.infra import rsvzone


def peers(iface: str) -> tuple:
    """Пиры интерфейса в зоне со слов ядра (`PeerState`: ключ, разрешённые адреса,
    рукопожатие, счётчики). Интерфейса или зоны нет, служба хоста отказала или
    не ответила — `ZoneError`."""
    if config.GUEST:
        raise rsvzone.ZoneError(rsvzone.GUEST_REFUSED)
    return tuple(rsvzone._call(f"счётчики {iface} в зоне", lambda: rsvzone._zone().iface_show(iface)))


def link_del(iface: str) -> bool:
    """Снять сторону линка слота в зоне. `False` — её там и не было; есть, а не
    снялась, или служба хоста отказала — `ZoneError`."""
    if config.GUEST:
        raise rsvzone.ZoneError(rsvzone.GUEST_REFUSED)
    return bool(rsvzone._call(f"линк {iface} в зоне", lambda: rsvzone._zone().link_del(iface)))
