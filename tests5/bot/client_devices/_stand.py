"""Стенд раздела «📱 Устройства» пользователя и гостя над подставным агентом: пользователь со своим профилем `P`
(слово маршрута `client`) или гость-держатель `H` без своего профиля (`invited`), подставные модули чтений карточки,
списка, мест и действий блокировки и удаления; главная — заглушкой (`conftest.mains`).

    async with entry(sockdir, USER) as s:
        w = await section(s)
        dp = dispatcher(s)
        await press(s, dp, DelDeviceCB(device_id=OWN, stage="ask"))

Мир — `Devices`: что агент отдаёт сейчас. Удалённое `devices.remove` пропадает из мира, и чтения после говорят
«устройства нет», как агент.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext

from awgbot.agent.access.model import HeldRef, Who
from awgbot.agent.blocks import api as blocks_api
from awgbot.agent.blocks.model import Blocked, Closure, DeviceClosure
from awgbot.agent.devices import api as devices_api
from awgbot.agent.devices.model import NO_DEVICE, Device, Held, Lent, Parties, Party, Removed, Seat
from awgbot.agent.identity.model import Issued
from awgbot.agent.people import api as people_api
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Switch
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import OVER_PROFILE, DeviceUsage, Flow, LimitSet, Usage
from awgbot.bot import routers
from awgbot.bot.place import Place
from awgbot.bot.store import nav
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes, Moment, Page
from awgbot.render import chat
from tests5.bot._agent import until
from tests5.bot._entry import Stand
from tests5.kit.tg import ok

UID, MID = 7, 500
P, H, FRIEND = 3, 9, 5                 # свой профиль, профиль-держатель гостя, профиль друга-владельца
OWN, SECOND, LENT, HELD = 1, 2, 3, 4   # своё, второе своё, своё переданное, от друга
ME = f"telegram:{UID}"
USER = Who(actor=ME, participant=UID, roles=["user"], profile=P, holder=None, held=[], name="", state="active")
GUEST = Who(actor=ME, participant=UID, roles=["holder"], profile=None, holder=H, held=[HeldRef(device=HELD, owner=FRIEND)],
            name="", state="invited")
NIL = Flow(rx=Bytes(0), tx=Bytes(0))
OPEN = Closure(reasons=[], shown=[])
MINE = Closure(reasons=["user"], shown=["user"])


def device(n: int, *, profile: int = P, holder: int | None = None, name: str = "") -> Device:
    return Device(id=n, profile=profile, holder=holder, name=name or f"dev{n}", address=f"192.0.2.{10 + n}",
                  iface="awg0", keyed=True, gateway=False, foreign=False, handover=False, pair=None, twin_of=None,
                  visible=True, created_at=Moment("2026-10-15T12:00:00+05:00"))


def usage(n: int) -> DeviceUsage:
    return DeviceUsage(device=n, limit=Bytes(0), profile_limit=Bytes(0), month=NIL, period=NIL, rf_month=NIL,
                       last_handshake=None, online=False)


def party(profile: int) -> Party:
    return Party(profile=profile, name=f"p{profile}", bindings=[])


@dataclass
class Devices:
    """Мир агента: устройства по номеру, причины на них, места своего профиля; `fakes` — подставные модули."""
    devices: dict[int, Device]
    closures: dict[int, Closure] = field(default_factory=dict)
    seat: Seat = field(default_factory=lambda: Seat(profile=P, used=2, limit=5, free=True))
    fakes: dict[str, Any] = field(default_factory=dict)
    limits: dict[int, int] = field(default_factory=dict)        # свой предел устройства, байт
    cap: int = 0                                                # предел профиля, байт
    rf_allowed: bool = False                                    # доступ через шлюзы разрешён профилю
    rf: dict[int, bool] = field(default_factory=dict)           # и включён на устройстве
    codes: int = 0                                              # выпущено кодов передачи

    def usage(self, n: int) -> DeviceUsage:
        return DeviceUsage(device=self.get(n).id, limit=Bytes(self.limits.get(n, 0)), profile_limit=Bytes(self.cap),
                           month=NIL, period=NIL, rf_month=NIL, last_handshake=None, online=False)

    def month(self) -> Usage:
        return Usage(profile=P, limit=Bytes(self.cap), bonus=Bytes(0), bonus_granted=False, month=NIL, period=NIL,
                     rf_month=NIL, removed=NIL, removed_gateways=NIL, resets_at=Moment("2026-12-01T00:00:00+05:00"))

    def put(self, n: int, limit: int) -> LimitSet:
        self.get(n)
        if self.cap and limit > self.cap:
            raise ApiError("failed", {"why": OVER_PROFILE, "limit": self.cap})
        self.limits[n] = limit
        return LimitSet(limit=Bytes(limit), opened=False)

    def add(self, name: str, limit: int = 0) -> Device:
        if self.cap and limit > self.cap:
            raise ApiError("failed", {"why": OVER_PROFILE, "limit": self.cap})
        n = max([*self.devices, 10]) + 1
        self.devices[n] = device(n, name=name)
        self.limits[n] = limit
        return self.devices[n]

    def rename(self, n: int, name: str) -> Device:
        self.devices[n] = replace(self.get(n), name=name)
        return self.devices[n]

    def handover(self, n: int) -> Issued:
        self.devices[n] = replace(self.get(n), handover=True)
        self.codes += 1
        return Issued(code=f"DUMMYCODE{self.codes}", expires_at=None)

    def get(self, n: int) -> Device:
        if n not in self.devices:
            raise ApiError("failed", {"why": NO_DEVICE})
        return self.devices[n]

    def parties(self, n: int) -> Parties:
        d = self.get(n)
        return Parties(device=n, owner=party(int(d.profile)), holder=None if d.holder is None else party(int(d.holder)))

    def held(self) -> list[Held]:
        return [Held(device=d, owner=party(int(d.profile))) for d in self.devices.values() if d.holder == H]

    def own(self) -> list[Device]:
        return [d for d in self.devices.values() if d.profile == P]

    def remove(self, n: int) -> Removed:
        d = self.devices.pop(self.get(n).id)
        return Removed(device=n, name=d.name, profile=d.profile, holder=d.holder)

    def block(self, n: int) -> Blocked:
        was = list(self.closures.get(self.get(n).id, OPEN).reasons)
        now = sorted({*was, "user"})
        self.closures[n] = Closure(reasons=now, shown=now)
        return Blocked(reasons=now, changed=now != was)

    def unblock(self, n: int) -> Blocked:
        was = list(self.closures.get(self.get(n).id, OPEN).reasons)
        now = [r for r in was if r != "user"]
        self.closures[n] = Closure(reasons=now, shown=now)
        return Blocked(reasons=now, changed=now != was)

    def switch(self, changes: list[Any]) -> int:
        """Как у агента: пропавшее пропускается, ответ — сколько изменилось."""
        new = {int(c.device): bool(c.on) for c in changes if int(c.device) in self.devices}
        changed = sum(1 for n, on in new.items() if self.rf.get(n, True) != on)
        self.rf.update(new)
        return changed

    def calls(self, module: str, op: str) -> list[Any]:
        return list(self.fakes[module].calls_of(op))


def mine() -> dict[int, Device]:
    """Пользователь: два своих, своё переданное держателю `H`, от друга."""
    return {OWN: device(OWN), SECOND: device(SECOND), LENT: device(LENT, holder=H),
            HELD: device(HELD, profile=FRIEND, holder=P)}


def held_only() -> dict[int, Device]:
    """Гость: одно переданное ему другом."""
    return {HELD: device(HELD, profile=FRIEND, holder=H)}


def _narrow(api: type, *names: str) -> type:
    return type(api.__name__, (), {"__module__": api.__module__, **{n: api.__dict__[n] for n in names}})


async def section(s: Stand, devices: dict[int, Device] | None = None) -> Devices:
    w = Devices(devices=mine() if devices is None else devices)
    dev = s.agent.module("devices", _narrow(devices_api.Api, "get", "parties", "seats", "held", "list", "lent", "remove",
                                            "rename", "add", "handover", "handover_regenerate"))
    dev.answer_with("rename", lambda device, name: w.rename(device, name))
    dev.answer_with("add", lambda profile, name, add_slot=False: w.add(name))
    dev.answer_with("handover", lambda device: w.handover(device))
    dev.answer_with("handover_regenerate", lambda device: w.handover(device))
    people = s.agent.module("people", _narrow(people_api.Api, "device_limited"))
    people.answer_with("device_limited", lambda profile, name, limit=0: w.add(name, int(limit)))
    dev.answer_with("get", lambda device: w.get(device)).answer_with("parties", lambda device: w.parties(device))
    dev.answer_with("seats", lambda profile: w.seat).answer_with("held", lambda holder: w.held())
    dev.answer_with("list", lambda profile, after=0, limit=50: Page(items=tuple(w.own()) if not after else ()))
    dev.answer_with("lent", lambda profile: [Lent(device=d, holder=party(int(d.holder or 0))) for d in w.own()
                                             if d.holder is not None])
    dev.answer_with("remove", lambda device: w.remove(device))
    traffic = s.agent.module("traffic", _narrow(traffic_api.Api, "of_device", "of_devices", "of_held",
                                                "limit_device_put", "month"))
    traffic.answer_with("of_device", lambda device: w.usage(device))
    traffic.answer_with("limit_device_put", lambda device, limit: w.put(device, int(limit)))
    traffic.answer_with("month", lambda profile: w.month())
    traffic.answer_with("of_devices", lambda profile: [usage(d.id) for d in w.own()])
    traffic.answer_with("of_held", lambda holder: [usage(h.device.id) for h in w.held()])
    blocks = s.agent.module("blocks", _narrow(blocks_api.Api, "device", "devices", "device_block", "device_unblock"))
    blocks.answer_with("device", lambda device: w.closures.get(w.get(device).id, OPEN))
    blocks.answer_with("devices", lambda profile: [DeviceClosure(device=d.id, reasons=list(c.reasons), shown=list(c.shown))
                                                   for d in w.own() for c in [w.closures.get(d.id, OPEN)]])
    blocks.answer_with("device_block", lambda device, reason: w.block(device))
    blocks.answer_with("device_unblock", lambda device, reasons: w.unblock(device))
    routing = s.agent.module("routing", _narrow(routing_api.Api, "device", "subject_put"))
    routing.answer_with("device", lambda device: Switch(device=device, on=w.rf.get(device, True), owner=P, held=False,
                                                        allowed=w.rf_allowed, gateway=False))
    routing.answer_with("subject_put", lambda profile, changes: w.switch(changes))
    w.fakes = {"devices": dev, "routing": routing, "traffic": traffic, "blocks": blocks, "people": people}
    s.tg.on("editMessageText", ok(True))
    nav.touch(s.db, Place(UID), MID)                            # нажимают живое меню: слой ложится на него, а не новым
    old = s.link.held()
    await s.agent.stop()
    await s.agent.start()
    await until(lambda: s.link.held() not in (None, old))
    return w


def dispatcher(s: Stand) -> Any:
    return routers.make_dispatcher("server", link=s.link, port=s.port, db=s.db, show_main=s._show_main, gate=s.gate)


def fsm(s: Stand, dp: Any) -> FSMContext:
    return dp.fsm.get_context(bot=s.bot, chat_id=UID, user_id=UID)


async def say(s: Stand, dp: Any, said: str) -> None:
    await dp.feed_update(s.bot, s.says(UID, said))


def sent(s: Stand) -> list[str]:
    """Тела новых сообщений, обычных и богатых."""
    return [m.text if m.__api_method__ == "sendMessage" else m.rich_message.html for m in s.tg.sent
            if m.__api_method__ in ("sendMessage", "sendRichMessage")]


async def press(s: Stand, dp: Any, data: CallbackData | str, mid: int = MID) -> None:
    await dp.feed_update(s.bot, s.presses(UID, data if isinstance(data, str) else data.pack(), mid=mid))


def calls(s: Stand, method: str) -> list[Any]:
    return [m for m in s.tg.sent if m.__api_method__ == method]


def answers(s: Stand) -> list[tuple[str | None, bool | None]]:
    """Ответы на нажатия: (текст всплывашки, окном ли)."""
    return [(m.text, m.show_alert) for m in calls(s, "answerCallbackQuery")]


def edits(s: Stand) -> list[str]:
    """Тела правок: текст или HTML богатого сообщения."""
    return [m.text if m.rich_message is None else m.rich_message.html for m in calls(s, "editMessageText")]


def stale_said(s: Stand) -> bool:
    """Ответ устаревшей кнопки: всплывашка каркаса и главная новым сообщением."""
    return chat.STALE_MENU in [t for t, _ in answers(s)] and [p.chat for p, _ in s.main] == [UID]


def ops(s: Stand, *names: str) -> list[str]:
    """Операции агента по порядку прихода (только названные)."""
    return [op for op, _ in s.agent.actors if op in names]


__all__ = ["FRIEND", "GUEST", "H", "HELD", "LENT", "ME", "MID", "MINE", "OPEN", "OWN", "P", "SECOND", "UID", "USER",
           "Devices", "answers", "calls", "device", "dispatcher", "edits", "fsm", "held_only", "mine", "ops", "party",
           "press", "say", "section", "sent", "stale_said", "usage"]
