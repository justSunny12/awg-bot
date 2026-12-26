"""_life.py — причины записи вокруг её жизни: рождение, смена владельца, снятие; уход профиля.
Зовутся в транзакции записи соседа (`devices`, `users`); адрес в ядре — после коммита.

Что устройство получает от владельца, такты заново не раздают: истечение ставится при смене статуса,
предел профиля — до отметки исчерпания. Поэтому всё нужное ложится сразу — с первой записи (закрытый
профиль — закрытое устройство) и при каждой смене владельца.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks._bits import ALL, PAUSED, mask_of
from awgbot.agent.blocks._core import FOLLOW, MANUAL_PROFILE, OWED, Core
from awgbot.agent.blocks.model import FROM_OWNER
from awgbot.agent.devices.model import Moving
from awgbot.agent.users.model import Leaving

DELETED: Final = "deleted"                               # причина архива причин снятой записи
_FROM_OWNER: Final = mask_of(FROM_OWNER)


def born(core: Core, device: DeviceId, profile: ProfileId) -> None:
    """Новая запись: причины, которые раздаёт профиль; двойник переезда рождается и с причинами своей
    первой записи (собственными тоже) — иначе переезд оказался бы амнистией."""
    pair = core.pair(device)
    if not pair or pair[0].gateway:
        return
    mask = core.owed(profile)
    if len(pair) > 1:
        mask |= core.store.device(pair[1].id)
    if mask:
        with core.store.tx():
            core.record(pair[0], mask, 0)


def moved(core: Core, device: DeviceId, donor: ProfileId, why: Moving) -> None:
    """Владелец сменился. Перевод (`moved`): причины нового ставятся, полученные от прежнего
    снимаются — следствия подписки и предела всегда, ручная причина профиля — если она есть у
    прежнего (на устройстве её не отличить от поставленной на нём самом); собственные причины
    устройства остаются. Держатель стал владельцем (`rehomed`): по новому владельцу — только срок и
    приостановка. Ставится и снимается одной записью: доступ не открывается и на миг, если закрыт и у
    нового владельца. Новый владелец — служебный профиль: ничего не меняется."""
    pair = core.pair(device)
    if not pair or pair[0].gateway:
        return
    rec = pair[0]
    owner = core.profile_or_none(rec.profile)
    if owner is None or owner.service:
        return
    reasons = core.store.profile(owner.id)
    if why == "moved":
        wanted = reasons & OWED
        drop = (_FROM_OWNER | (core.store.profile(donor) & MANUAL_PROFILE)) & ~wanted
    else:
        wanted = reasons & FOLLOW
        drop = FOLLOW & ~wanted
    have = core.store.device(rec.id)
    if (have | wanted) & ~drop == have:
        return
    with core.store.tx():
        core.record(rec, wanted, drop)


def gateway(core: Core, device: DeviceId) -> None:
    """Устройство стало шлюзом: причины прочь у обеих записей пары, адреса открываются после коммита."""
    with core.store.tx():
        for rec in core.pair(device):
            core.record(rec, 0, ALL)


def leaving(core: Core, device: DeviceId, archive: bool) -> None:
    """Запись снимается (пир уже снят): причины — в историю и прочь; адрес открывается после коммита.
    `archive=False` — устройства не было: причины прочь без строки истории. Уходит половина пары переезда
    (финал снимает первую запись, отмена — двойника) — тоже без строки: устройство живёт второй записью с теми
    же причинами, и «снято» в истории было бы ложью. Снятие устройства целиком в окне `devices` проводит так
    же — двойник половиной пары, затем первую запись одну, — и строка истории на устройство одна."""
    mask = core.store.device(device)
    pair = core.pair(device)
    with core.store.tx():
        if mask and archive and len(pair) < 2:
            owner = pair[0].profile if pair else None
            core.store.device_archive(device, owner, mask, core.clock.moment(), DELETED)
        core.store.device_drop(device)
        if mask and pair:
            core.gate.touch(device, pair[0].address)


def profile_leaving(core: Core, profile: ProfileId, why: Leaving) -> None:
    """Профиль уходит: открытый эпизод блокировки — в историю, причины прочь."""
    mask = core.store.profile(profile)
    with core.store.tx():
        if mask & ~PAUSED:
            core.store.profile_archive(profile, mask & ~PAUSED, core.clock.moment(), why)
        core.store.profile_drop(profile)


__all__ = ["DELETED", "born", "gateway", "leaving", "moved", "profile_leaving"]
