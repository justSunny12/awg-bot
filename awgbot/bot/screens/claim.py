"""claim.py — предъявление кода у агента: что бот читает вокруг него и каким словом отвечает на отказ.

Код (приглашение профиля, передача устройства) предъявляется одним действием `identity.claim`; его
ответ называет только участника и цель. Остальное бот читает сам:
  • до предъявления — что человек держит и от кого (переданные устройства и стороны первого из них):
    это то, что переедет к нему при приглашении, и даритель в отказе по правилу одного дарителя;
  • после — цель (устройство, профиль) и её стороны: экраны и уведомления новой роли.

Стороны текстам нужны полями прежнего профиля (`client_link`, `profile_link`): имя профиля, имя и
короткое имя аккаунта, номер аккаунта — по первой привязке Telegram, как у остальных экранов.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final, Mapping

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device, Parties, Party
from awgbot.agent.identity.model import AWAY
from awgbot.bot.screens import devices as dv
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals.identity import OP
from awgbot.common import idwire
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_BATCH

_CHAT: Final = "telegram"       # поставщик, чья привязка — ссылка на человека в тексте
INVALID: Final = "code_unknown"  # причина, чьи слова — «такого кода нет»


@dataclass(frozen=True)
class Person:
    """Сторона полями, которые читают ссылки на человека в текстах (см. шапку)."""
    id: int
    name: str
    tg_name: str = ""
    tg_username: str = ""
    tg_id: int | None = None


def person(party: Party) -> Person:
    """Сторона из ответа `devices.parties`; привязки Telegram нет — без аккаунта."""
    chat = next((b for b in party.bindings if b.provider == _CHAT), None)
    if chat is None:
        return Person(id=int(party.profile), name=party.name)
    return Person(id=int(party.profile), name=party.name, tg_name=chat.label, tg_username=chat.handle,
                  tg_id=idwire.account(chat.subject))


@dataclass(frozen=True)
class Held:
    """Что человек держит: устройства (в порядке передачи) и их владелец; не держит — пусто."""
    devices: list[dv.DeviceView] = field(default_factory=list)
    donor: Person | None = None


async def held(agent: Any, who: Who) -> Held:
    """Переданные человеку устройства и их владелец — по ответу «кто я» и пачке чтений (держателю
    свои переданные агент даёт читать по одному); не держит — пусто."""
    ids = [int(d) for d in who.held]
    if not ids:
        return Held()
    calls = [agent.devices.get.call(d) for d in ids] + [agent.devices.parties.call(ids[0])]
    got: list[Any] = []
    for i in range(0, len(calls), MAX_BATCH):
        got += await agent.batch(*calls[i:i + MAX_BATCH])
    found: list[Device] = got[:-1]
    sides: Parties = got[-1]
    return Held([dv.view(d) for d in found], person(sides.owner))


@dataclass(frozen=True)
class Target:
    """Устройство, открытое кодом передачи, и его стороны — после предъявления."""
    device: dv.DeviceView
    owner: Person


async def target(agent: Any, device: int) -> Target:
    """Устройство и его владелец одной пачкой: теперь человек его держит — агент даёт их читать."""
    dev, sides = await agent.batch(agent.devices.get.call(int(device)), agent.devices.parties.call(int(device)))
    return Target(dv.view(dev, None, sides), person(sides.owner))


def told(error: ApiError) -> bool:
    """Отказ, на который отвечают словами экрана активации: предметный отказ кода. Решения базы пишет
    второй сервер пары — не так: это слова отказа действий, их скажет общий обработчик ошибок."""
    return error.name == "failed" and error.data.get("why") != AWAY


def said(error: ApiError, keep: frozenset[str] = frozenset(), extra: Mapping[str, object] | None = None) -> str:
    """Слова отказа предъявления: причина из `keep` — её словами, прочие — «такого кода нет» (так
    отвечал бот на любой иной отказ кода). `extra` — что бот дочитал к данным отказа (держит, даритель)."""
    why = error.data.get("why")
    data: dict[str, object] = {**error.data, **(extra or {})}
    if why not in keep:
        data["why"] = INVALID
    found = refusals.said(error.name, data, OP)
    return found.text if found is not None else ""


__all__ = ["Held", "INVALID", "Person", "Target", "held", "person", "said", "target", "told"]
