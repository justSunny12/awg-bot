"""_say.py — кому и как модуль subscription говорит: адресаты, поля событий, причины на профиле и
устройствах.

Адресат — участник профиля или держателя устройства, если у него есть привязка чата
(`users.person().reachable`): у кого её нет, тому и прежде не писали. Администратору — адресатом по
умолчанию. Тот, кто действует, о своём действии событием не узнаёт: итог он видит сам. Слова — шаблоны
интерфейса: здесь только имя события, вариант и поля. События — в транзакции действия: откат — слов нет.
"""
from __future__ import annotations

from awgbot.agent.access.model import ProfileId
from awgbot.agent.blocks.model import Reason
from awgbot.agent.devices.model import Device
from awgbot.agent.subscription._ctx import Ctx
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.proto.eventq import To


def ref(ctx: Ctx, profile: ProfileId) -> dict[str, object]:
    """Поле-ссылка события на профиль: номер и имя сейчас."""
    return {"id": int(profile), "name": str(ctx.users.person(profile).name)}


def device_ref(device: Device) -> dict[str, object]:
    return {"id": int(device.id), "name": str(device.name)}


def to(ctx: Ctx, profile: ProfileId, role: str) -> To | None:
    person = ctx.users.person(profile)
    if person.participant is None or not person.reachable:
        return None
    return To(role="holder" if role == "holder" else "user", participant=int(person.participant))


def owner(ctx: Ctx, profile: ProfileId) -> To | None:
    """Владелец адресатом слова об условиях и сроке: профилю администратора не говорится — правку он видит на экране,
    а о сроке ему скажет слово администратору, со своей кнопкой."""
    person = ctx.users.person(profile)
    if person.admin or person.participant is None or not person.reachable:
        return None
    return To(role="user", participant=int(person.participant))


def holders(ctx: Ctx, profile: ProfileId) -> list[tuple[Device, To]]:
    """Устройства профиля, переданные держателям, которым есть кому написать."""
    out: list[tuple[Device, To]] = []
    for d in ctx.devices.of_profile(profile):
        if d.holder is None:
            continue
        t = to(ctx, d.holder, "holder")
        if t is not None:
            out.append((d, t))
    return out


def open_completely(ctx: Ctx, device: Device) -> bool:
    """На устройстве не осталось ни одной причины: только тогда держателю «доступ вернулся» — об иных
    причинах (администратор, трафик) скажет их поток."""
    return not ctx.blocks.device_reasons(device.id)


def reason(ctx: Ctx, profile: ProfileId, what: Reason, on: bool) -> None:
    """Причина на профиле и всех его устройствах (пару переезда закрывает модуль блокировок)."""
    ctx.blocks.profile_put(profile, what, on)
    for d in ctx.devices.of_profile(profile):
        ctx.blocks.device_put(d.id, what, on)


def withdraw(ctx: Ctx, profile: ProfileId, *, expired: bool = False, paused: bool = False) -> None:
    """Условие кончилось — ждущие слова о нём сняты у всех адресатов: `expired` — нить профиля («истекла»
    владельцу и администратору) и нити устройств держателей; `paused` — нити приостановки устройств держателей.
    Слово «вернулся» говорят не всем (владельцу — по `notify`, держателю — при устройстве, открытом совсем),
    поэтому отбоем ждущее не снять. Устройства — все устройства профиля: ключ нити от держателя не зависит, и
    слово бывшему держателю (устройство вернули владельцу) ждёт на той же нити; снятие нити, которой не
    выпускали, пусто."""
    field = {"id": int(profile)}
    if expired:
        ctx.events.withdraw(events_load.thread_key(ev.evt_subscription_expired, "", {"profile": field}))
    for d in ctx.devices.of_profile(profile):
        fields = {"profile": field, "device": {"id": int(d.id)}}
        if expired:
            ctx.events.withdraw(events_load.thread_key(ev.evt_subscription_expired, "", fields))
        if paused:
            ctx.events.withdraw(events_load.thread_key(ev.evt_subscription_paused, "", fields))


__all__ = ["device_ref", "holders", "open_completely", "owner", "reason", "ref", "to", "withdraw"]
