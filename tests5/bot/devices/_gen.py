"""Обвязка тестов выдачи: подставной агент с устройствами администратора и конфигом, диспетчер роли сервера над
стендом входа (`tests5/bot/_entry.py`), администратор со своим профилем; профили — для старой «Выдать конфиг»."""
from __future__ import annotations

import base64
from typing import Any, Sequence

from aiogram import Dispatcher

from awgbot.agent.access.model import Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import DeviceClosure
from awgbot.agent.configs import api as configs_api
from awgbot.agent.configs.model import Config
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.users import api as users_api
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import routers
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Page
from tests5.bot._agent import until
from tests5.bot._entry import BOT_ID, WHEN
from tests5.kit.tg import ok

UID, MID, ADM = 7, 500, 2
VPN = "vpn://" + base64.urlsafe_b64encode(b"\xab" * 48).rstrip(b"=").decode()
CONF = "[Interface]\nPrivateKey = DUMMY\n"


def me() -> Who:
    """Администратор со своим профилем `ADM`."""
    return Who(actor=f"telegram:{UID}", participant=UID, roles=["admin"], profile=ADM, holder=None, held=[], name="",
               state="active")


def device(n: int, name: str = "Phone", *, keyed: bool = True, gateway: bool = False) -> Device:
    return Device(id=n, profile=ADM, holder=None, name=name, address=f"192.0.2.{n}", iface="awg0",  # type: ignore[arg-type]
                  keyed=keyed, gateway=gateway, foreign=False, handover=False, pair=None, twin_of=None, visible=True,
                  created_at="2026-01-01T00:00:00+00:00")


def profile(n: int, *, admin: bool = False, service: bool = False) -> Profile:
    return Profile(id=n, name=f"P{n}", kind="owner", service=service, admin=admin, state="active",
                   participant=None if service else n, device_limit=3,
                   created_at="2026-01-01T00:00:00+00:00")  # type: ignore[arg-type]


def narrow(api: type, *names: str) -> type:
    """Договор, суженный до нужных операций: подставной агент не обязан передавать прочие."""
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


def message(mid: int) -> dict[str, Any]:
    return {"message_id": mid, "date": int(WHEN.timestamp()), "chat": {"id": UID, "type": "private"},
            "from": {"id": BOT_ID, "is_bot": True, "first_name": "Alpha"}, "text": "m"}


class Section:
    """Подставные модули раздела; `configs` — модуль конфига (его вызовы видит тест)."""

    def __init__(self, s: Any, devices: Sequence[Device], refuse: tuple[str, dict[str, Any]] | None,
                 closures: Sequence[DeviceClosure], profiles: Sequence[Profile]) -> None:
        by_id = {int(d.id): d for d in devices}
        by_n = {int(p.id): p for p in profiles}

        def get_profile(profile: int) -> Profile:
            if profile not in by_n:
                raise ApiError("failed", {"why": NO_PROFILE})
            return by_n[profile]

        def get(device: int) -> Device:
            if device not in by_id:
                raise ApiError("failed", {"why": NO_DEVICE})
            return by_id[device]
        self.devices = s.agent.module("devices", narrow(devices_api.Api, "get", "list", "lent")) \
            .answer_with("get", get) \
            .answer_with("list", lambda profile, after, limit: Page(items=tuple(devices), next=None)) \
            .answer("lent", [])
        self.configs = s.agent.module("configs", narrow(configs_api.Api, "of_device"))
        if refuse is not None:
            self.configs.refuse("of_device", *refuse)
        else:
            self.configs.answer_with("of_device", lambda device: Config(device=device, conf=CONF, vpn=VPN))  # type: ignore[arg-type]
        s.agent.module("traffic", narrow(traffic_api.Api, "of_devices")).answer("of_devices", [])
        s.agent.module("blocks", narrow(blocks_api.Api, "devices")).answer("devices", list(closures))
        self.users = s.agent.module("users", narrow(users_api.Api, "get")).answer_with("get", get_profile)


async def section(s: Any, devices: Sequence[Device], *, refuse: tuple[str, dict[str, Any]] | None = None,
                  closures: Sequence[DeviceClosure] = (),
                  profiles: Sequence[Profile] = ()) -> tuple[Dispatcher, Section]:
    """Подставной агент раздела с нового подъёма и диспетчер роли сервера."""
    got = Section(s, devices, refuse, closures, profiles)
    s.tg.on("editMessageText", ok(True)).on("sendDocument", ok(message(901))).on("sendAnimation", ok(message(902)))
    old = s.link.held()
    await s.agent.stop()                              # модули подставного агента — с нового подъёма
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    dp = routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)
    return dp, got


async def press(s: Any, dp: Dispatcher, data: str) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data, mid=MID))


def sent(s: Any, method: str) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == method]


__all__ = ["ADM", "CONF", "MID", "UID", "VPN", "Section", "device", "me", "message", "narrow", "press", "profile",
           "section", "sent"]
