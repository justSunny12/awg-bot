"""held.py — экраны гостя-держателя над клиентом агента: главная, «📱 Устройства», карточка устройства.

Гость-держатель — профиль без своей подписки: держит устройства, переданные ему одним владельцем.
Тексты и клавиатуры читают устройства по прежним именам полей (вид устройства — bot/screens/devices),
профиль владельца — тоже прежними именами (`block_reason`, `pause_mode`, `status`, `period_end`,
`traffic_limit`, `tg_name` …): вид `DonorView` собирается из ответов агента и отдаёт те же значения.

Обходы агента. Какие устройства гость держит сейчас — свежий ответ «кто я» (`access.whoami`): в
данных события он из кэша охраны входа, а держателю перечень по профилю (`devices.held`) не открыт.
Главная — пачка «кто я», живость сервера, РФ-доступ профиля-держателя; затем пачка по удерживаемым
(устройство, расход, стороны) с подпиской владельца (`devices.donor`) и его пределом трафика
(`traffic.owner_limit`) — их номеров до первой пачки не знать. Устройство, которого между пачками
не стало (снято, ушло другому), на экран не попадает. Список — «кто я» и та же пачка без владельца;
карточка — пачка карточки устройства (bot/screens/devices), только если устройство удерживает он.

Имя гостя на главной — как его зовёт Telegram (подпись основной привязки; её же держит сторона
устройства), без неё — имя профиля. Без удерживаемых устройств подписи сторон нет: имя берётся из
аккаунта в событии, вне события — имя из ответа «кто я».
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from awgbot.agent.access.model import Who
from awgbot.agent.blocks.model import mask_of
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts
from awgbot.bot.callbacks import FriendCB
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import homebridge
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_BATCH

_LABEL_MAX: Final = 128           # подпись аккаунта — как её пишет охрана входа (`identity.label_put`)
_PER_DEVICE: Final = 3            # чтений на устройство: устройство, расход, стороны


@dataclass(frozen=True)
class DonorView:
    """Профиль владельца удерживаемых устройств — прежними именами полей главной гостя."""
    id: int
    name: str
    block_reason: int                     # маска причин блокировки профиля владельца, как в базе
    status: str
    period_end: str | None
    pause_mode: str | None
    traffic_limit: int                    # предел трафика профиля владельца: против него — расход устройства
    tg_name: str = ""
    tg_username: str = ""
    tg_id: int | None = None
    notified_thresholds: bool = False     # «🟡 истекает» гостю не показывается


@dataclass(frozen=True)
class Main:
    """Всё о главной гостя (см. шапку)."""
    holder: int                           # профиль-держатель
    name: str
    server_ok: bool
    devices: list[dv.DeviceView]
    donor: DonorView | None
    legacy: homebridge.Legacy


def holder_of(who: Who) -> int | None:
    """Профиль-держатель гостя из ответа «кто я»; не держатель — `None`."""
    return None if who.holder is None else int(who.holder)


def label_of(user: Any) -> str:
    """Подпись аккаунта Telegram из события — как её пишет охрана входа; события нет — пусто."""
    if user is None:
        return ""
    return str(getattr(user, "full_name", "") or getattr(user, "username", "") or "").strip()[:_LABEL_MAX]


def _gone(got: Any) -> bool:
    return isinstance(got, ApiError) and dv.gone(got)


async def _read(agent: Any, numbers: list[int], extra: list[Any]) -> tuple[list[dv.DeviceView], list[Any]]:
    """Удерживаемые устройства по номерам (в их порядке) и ответы `extra` — пачками не больше предела
    кадра. Устройства, которого уже нет (или оно уже не гостя), в перечне нет; прочий отказ — наверх."""
    calls: list[Any] = []
    for number in numbers:
        calls += [agent.devices.get.call(number), agent.traffic.of_device.call(number),
                  agent.devices.parties.call(number)]
    calls += extra
    got: list[Any] = []
    for i in range(0, len(calls), MAX_BATCH):
        got += await agent.batch(*calls[i:i + MAX_BATCH], partial=True)
    views: list[dv.DeviceView] = []
    for i in range(len(numbers)):
        dev, use, sides = got[i * _PER_DEVICE:(i + 1) * _PER_DEVICE]
        if any(_gone(x) for x in (dev, use, sides)):
            continue
        for x in (dev, use, sides):
            if isinstance(x, ApiError):
                raise x
        views.append(dv.view(dev, use, sides))
    return views, got[len(numbers) * _PER_DEVICE:]


async def listing(agent: Any) -> list[dv.DeviceView]:
    """Удерживаемые гостем устройства — в порядке передачи, с расходом и сторонами."""
    me: Who = await agent.access.whoami()
    return (await _read(agent, [int(d) for d in me.held], []))[0]


def _donor(found: Any, limit: int, owner: dv.DeviceView) -> DonorView:
    """Вид владельца из ответа `devices.donor`, предела `traffic.owner_limit` и стороны-владельца
    устройства (как его назвать)."""
    return DonorView(id=int(found.profile), name=found.name, block_reason=mask_of(list(found.blocked)),
                     status=str(found.status), period_end=found.end, pause_mode=found.pause,
                     traffic_limit=int(limit), tg_name=owner.owner_tg_name, tg_username=owner.owner_tg_username,
                     tg_id=owner.owner_tg_id)


async def main(agent: Any, who: Who, user: Any = None) -> Main | None:
    """Всё о главной гостя (см. шапку); не держатель — `None`."""
    holder = holder_of(who)
    if holder is None:
        return None
    me, ok, shown = await agent.batch(agent.access.whoami.call(), agent.health.server_ok.call(),
                                      agent.routing.shown.call(holder))
    numbers = [int(d) for d in me.held]
    extra = [agent.devices.donor.call(numbers[0]), agent.traffic.owner_limit.call(numbers[0])] if numbers else []
    devs, tail = await _read(agent, numbers, extra)
    donor = None
    if devs and tail and not any(isinstance(x, ApiError) for x in tail):
        found, limit = tail
        donor = _donor(found, int(limit), devs[0])
    elif devs and tail:
        # первое устройство ушло между пачками — владелец тот же: читаем по первому оставшемуся
        found, limit = await agent.batch(agent.devices.donor.call(devs[0].id),
                                         agent.traffic.owner_limit.call(devs[0].id))
        donor = _donor(found, int(limit), devs[0])
    name = (devs[0].holder_tg_name or devs[0].holder_name) if devs else (label_of(user) or str(me.name))
    return Main(holder=holder, name=name, server_ok=bool(ok), devices=devs, donor=donor,
                legacy=homebridge.facts(shown))


def main_parts_of(found: Main) -> tuple[str, Any]:
    legacy = found.legacy
    text = texts.greeting_guest(found.name, found.server_ok, found.donor, found.devices, legacy.routing_ok,
                                routing_on=legacy.routing_on, bot_username=legacy.bot_username)
    return text, kb.guest_main(routing_visible=legacy.routing_visible, client_id=found.holder,
                               has_devices=bool(found.devices))


async def main_parts(agent: Any, who: Who, user: Any = None) -> tuple[str, Any] | None:
    """(текст, клавиатура) главной гостя; не держатель — `None`."""
    found = await main(agent, who, user)
    return None if found is None else main_parts_of(found)


def list_parts(devs: list[dv.DeviceView], who: Who, chat_id: int = 0) -> tuple[str, Any]:
    """(текст, клавиатура) «📱 Устройства» гостя."""
    return (texts.devices_header(len(devs), 0, devs, guest=True),
            kb.guest_devices(devs, page=paging.page_of(chat_id or dv.account_of(who), "gdevices")))


async def list_screen(agent: Any, who: Who, chat_id: int = 0) -> tuple[str, Any]:
    return list_parts(await listing(agent), who, chat_id)


async def card(agent: Any, who: Who, device: int | None) -> dv.Card | None:
    """Карточка устройства, которое гость удерживает; чужое, своё у владельца и несуществующее — `None`."""
    found = await dv.card(agent, int(device or 0))
    if found is None or found.device.holder_client_id is None or found.device.holder_client_id != holder_of(who):
        return None
    return found


def card_parts(found: dv.Card) -> tuple[str, Any]:
    return (texts.device_card_held(found.device, found.owner_limit),
            kb.held_device_actions(found.device, FriendCB(action="list").pack(), cb_cls=FriendCB))


async def card_screen(agent: Any, who: Who, device: int | None) -> tuple[str, Any] | None:
    """(текст, клавиатура) карточки удерживаемого устройства; нет его у гостя — `None`."""
    found = await card(agent, who, device)
    return None if found is None else card_parts(found)


__all__ = ["DonorView", "Main", "card", "card_parts", "card_screen", "holder_of", "label_of", "list_parts",
           "list_screen", "listing", "main", "main_parts", "main_parts_of"]
