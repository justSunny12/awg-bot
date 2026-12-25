"""Стенд раздела «РФ-доступ» над подставным агентом: пользователь (свой профиль `P`), администратор (свой `A`, чужой —
`P`) и гость (держит переданное от `P` профилем `H`); подставные чтения и действия `routing`, `devices`, `users`."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from aiogram.filters.callback_data import CallbackData

from awgbot.agent.access.model import HeldRef, Who
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import Device, Held, Party
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import DomainsAdded, Subject, Switch
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import Profile
from awgbot.bot import routers
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.types import Moment
from tests5.bot._agent import until
from tests5.bot._entry import Stand
from tests5.kit.tg import ok

UID, MID = 7, 500
P, A, H = 3, 2, 8
ME = f"telegram:{UID}"
AT = Moment("2026-11-15T18:05:00+05:00")
_WHO: dict[str, Any] = dict(actor=ME, participant=UID, held=[], name="", state="active")
USER = Who(**{**_WHO, "roles": ["user"], "profile": P, "holder": None})
ADMIN = Who(**{**_WHO, "roles": ["admin"], "profile": A, "holder": None})
GUEST = Who(**{**_WHO, "roles": ["holder"], "profile": None, "holder": H, "held": [HeldRef(device=31, owner=P)],
               "state": "invited"})


def device(n: int, owner: int, name: str, holder: int | None = None) -> Device:
    fields: dict[str, Any] = dict(id=n, profile=owner, holder=holder, name=name, address=f"10.9.{n // 256}.{n % 256}", iface="awg0",
                                  keyed=True, gateway=False, foreign=False, handover=False, pair=None, twin_of=None,
                                  visible=True, created_at=AT)
    return Device(**fields)


def switch(n: int, on: bool, owner: int = P, held: bool = False) -> Switch:
    return Switch(device=n, on=on, owner=owner, held=held, allowed=True, gateway=False)


DEVICES = {21: device(21, P, "iPhone"), 22: device(22, P, "Ноутбук"), 31: device(31, P, "Планшет", holder=H)}
SUBJECT = Subject(profile=P, state="up", devices=[switch(21, True), switch(22, False)], lent=[], on=1, total=2)
GUEST_SUBJECT = Subject(profile=H, state="up", devices=[switch(31, False, held=True)], lent=[], on=0, total=1)
OFF = Subject(profile=P, state="off", devices=[], lent=[], on=0, total=0)
DOMAINS = ["sber.ru", "ozon.ru", "gosuslugi.ru"]
OWNER = Party(profile=P, name="Вася", bindings=[])
ADDED = DomainsAdded(added=["sber.ru"], refused=[], over_limit=0, limit=100, routed_now=1, routed_later=0)


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


@dataclass
class Section:
    rt: Any
    dev: Any
    users: Any


async def section(s: Stand, *, subject: Subject = SUBJECT, domains: list[str] | None = None) -> Section:
    rt = s.agent.module("routing", _narrow(routing_api.Api, "subject", "domains", "subject_put", "domains_add",
                                          "domain_remove", "domains_clear"))
    # закрытый раздел — у всех ролей; открытый — гостю его переданное
    rt.answer_with("subject", lambda profile: GUEST_SUBJECT if profile == H and subject is SUBJECT else subject)
    rt.answer("domains", list(DOMAINS if domains is None else domains)).answer("subject_put", 1)
    rt.answer("domains_add", ADDED).answer("domain_remove", True).answer("domains_clear", 3)
    dev = s.agent.module("devices", _narrow(devices_api.Api, "get", "held", "lent"))
    dev.answer_with("get", lambda device: DEVICES[device]).answer("lent", [])
    dev.answer("held", [Held(device=DEVICES[31], owner=OWNER)])
    users = s.agent.module("users", _narrow(users_api.Api, "get"))
    users.answer("get", Profile(id=P, name="Вася", kind="owner", service=False, admin=False, state="active",
                                participant=9, device_limit=5, created_at=AT))
    s.tg.on("editMessageText", ok(True))
    nav.set_live(s.db, Place(UID), MID)              # нажимают живое меню
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return Section(rt=rt, dev=dev, users=users)


def dispatcher(s: Stand) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


async def press(s: Stand, dp: Any, data: CallbackData | str, mid: int = MID) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data if isinstance(data, str) else data.pack(), mid=mid))


async def say(s: Stand, dp: Any, text: str) -> None:
    await dp.feed_update(s.bot, s.says(UID, text))


def calls(s: Stand, method: str) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == method]


def answers(s: Stand) -> list[tuple[str | None, bool | None]]:
    return [(m.text, m.show_alert) for m in calls(s, "answerCallbackQuery")]


def edits(s: Stand) -> list[str]:
    """Тела правок: текст или HTML богатого сообщения."""
    return [m.text if m.rich_message is None else m.rich_message.html for m in calls(s, "editMessageText")]


__all__ = ["A", "ADDED", "ADMIN", "DEVICES", "DOMAINS", "GUEST", "GUEST_SUBJECT", "H", "ME", "MID", "OFF", "P",
           "SUBJECT", "Section", "UID", "USER", "answers", "calls", "device", "dispatcher", "edits", "press", "say",
           "section", "switch"]
