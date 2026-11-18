"""_say.py — кому и как модуль traffic называет людей в событиях.

Адресат — участник профиля в роли (`user` — владелец, `holder` — держатель переданного устройства),
если у него есть привязка чата (`users.person().reachable`): у кого её нет, тому и прежде не писали.
Администратору — адресатом по умолчанию. Слова — шаблоны интерфейса: здесь только имя события,
вариант и поля.
"""
from __future__ import annotations

from awgbot.agent.access.model import ProfileId
from awgbot.agent.devices.model import Device
from awgbot.agent.users import api as users_api
from awgbot.proto.eventq import To


def ref(users: users_api.Api, profile: ProfileId) -> dict[str, object]:
    """Поле-ссылка события на профиль: номер и имя сейчас (профиля нет — имя пусто)."""
    return {"id": int(profile), "name": str(users.person(profile).name)}


def device_ref(device: Device) -> dict[str, object]:
    return {"id": int(device.id), "name": str(device.name)}


def to(users: users_api.Api, profile: ProfileId, role: str) -> To | None:
    """Участник профиля адресатом в роли `role`; некому написать — `None`."""
    person = users.person(profile)
    if person.participant is None or not person.reachable:
        return None
    return To(role="holder" if role == "holder" else "user", participant=int(person.participant))


__all__ = ["device_ref", "ref", "to"]
