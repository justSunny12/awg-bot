"""devices.py — «📱 Устройства» пользователя и карточка устройства: чтения у агента, сборка — здесь.

Тексты и клавиатуры экрана читают устройство по прежним именам полей (`traffic_rx_month`,
`last_handshake`, `holder_tg_name`, `friend_status` …). Вид устройства (`DeviceView`) собирается
из ответов агента — устройство, его расход, его стороны — и отдаёт те же значения под теми же
именами, поэтому текст печатает прежние байты. Какую привязку стороны показать ссылкой, решает
бот: первую привязку Telegram, как прежде.

Обходы агента. Карточка — одна пачка: устройство, расход, стороны, предел профиля-владельца.
Список — пачка своего и переданного профилю: устройства, места, профиль, расход своих; если
среди своих есть переданные другу или профиль держит чужие — вторая пачка, стороны этих
устройств и расход чужих: их номеров до первой пачки не знать.

Права — у агента: чужое устройство он не отдаёт (`denied{owner}`), несуществующее —
`failed{no_device}`; экран для обоих один — «устройства нет», как прежде.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from awgbot.agent.access.model import Who
from awgbot.agent.blocks.model import mask_of
from awgbot.agent.devices.model import NO_DEVICE, Device, Parties, Party
from awgbot.agent.traffic.model import OVER_PROFILE, DeviceUsage
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts
from awgbot.bot.callbacks import Menu
from awgbot.common import idwire
from awgbot.bot.errors import error_text
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_BATCH
from awgbot.render.textfmt.base import _BYTES_PER_GB

PAGE: Final = 200               # устройств за одно чтение перечня: у профиля пользователя столько не бывает
_CHAT: Final = "telegram"       # поставщик, чья привязка — ссылка на человека в тексте


@dataclass(frozen=True)
class Friend:
    """Ждущий код передачи — как его видят значок состояния и кнопки (`friend.status`)."""
    status: str = "pending"


@dataclass(frozen=True)
class DeviceView:
    """Устройство полями с прежними именами (см. шапку)."""
    id: int
    client_id: int
    name: str
    is_managed: bool                      # закрытый ключ у сервера есть: конфиг выдаётся
    is_gateway: bool
    block_reason: int                     # маска причин блокировки, как в базе
    handover: bool                        # выпущен код передачи и ещё не предъявлен
    holder_client_id: int | None
    created_at: str
    traffic_limit: int = 0
    traffic_rx_month: int = 0
    traffic_tx_month: int = 0
    last_handshake: int | None = None     # unix
    online: bool = False                  # на связи — ответ агента (`traffic`): значок и «в сети» берут его
    holder_name: str = ""
    holder_tg_name: str = ""
    holder_tg_username: str = ""
    holder_tg_id: int | None = None
    owner_name: str = ""
    owner_tg_name: str = ""
    owner_tg_username: str = ""
    owner_tg_id: int | None = None
    address: str = ""                     # адрес в туннеле: его показывает карточка администратора

    @property
    def is_lent(self) -> bool:
        return self.holder_client_id is not None

    @property
    def friend(self) -> Friend | None:
        return Friend() if self.handover else None

    @property
    def friend_status(self) -> str | None:
        if self.is_lent:
            return "active"
        return "pending" if self.handover else None


def _unix(moment: str | None) -> int | None:
    return None if not moment else int(datetime.fromisoformat(moment).timestamp())


def _person(party: Party | None) -> tuple[str, str, str, int | None]:
    """(имя профиля, имя аккаунта, короткое имя, номер аккаунта) — по первой привязке Telegram."""
    if party is None:
        return "", "", "", None
    chat = next((b for b in party.bindings if b.provider == _CHAT), None)
    if chat is None:
        return party.name, "", "", None
    return party.name, chat.label, chat.handle, idwire.account(chat.subject)


def view(device: Device, use: DeviceUsage | None = None, parties: Parties | None = None) -> DeviceView:
    """Вид устройства из ответов `devices.get` (или элемента перечня), `traffic.of_device` и
    `devices.parties`; расхода нет — нули, сторон нет — пустые имена."""
    holder = _person(parties.holder if parties is not None else None)
    owner = _person(parties.owner if parties is not None else None)
    return DeviceView(
        id=int(device.id), client_id=int(device.profile), name=device.name, is_managed=bool(device.keyed),
        is_gateway=bool(device.gateway), block_reason=mask_of(list(device.blocked)), handover=bool(device.handover),
        holder_client_id=None if device.holder is None else int(device.holder), created_at=str(device.created_at),
        traffic_limit=int(use.limit) if use is not None else 0,
        traffic_rx_month=int(use.month.rx) if use is not None else 0,
        traffic_tx_month=int(use.month.tx) if use is not None else 0,
        last_handshake=_unix(use.last_handshake) if use is not None else None,
        online=bool(use.online) if use is not None else False,
        holder_name=holder[0], holder_tg_name=holder[1], holder_tg_username=holder[2], holder_tg_id=holder[3],
        owner_name=owner[0], owner_tg_name=owner[1], owner_tg_username=owner[2], owner_tg_id=owner[3],
        address=str(device.address))


def profile_of(who: Who) -> int | None:
    """Профиль человека в чате: свой, иначе профиль-держатель (как его находит охрана входа)."""
    return who.profile if who.profile is not None else who.holder


def account_of(who: Who) -> int:
    """Номер аккаунта чата из актора «кто я» (`telegram:<номер>`); не он — 0."""
    _, _, number = str(who.actor).partition(":")
    return idwire.account(number) or 0


def gone(error: ApiError) -> bool:
    """Отказ, после которого устройства для этого человека нет: чужое или не существует."""
    return error.name == "denied" or (error.name == "failed" and error.data.get("why") == NO_DEVICE)


async def device(agent: Any, number: int | None) -> Device | None:
    """Устройство, которое человек видит (своё или удерживаемое); чужое, несуществующее и не
    названное — `None`."""
    if not number:
        return None
    try:
        found: Device = await agent.devices.get(int(number))
    except ApiError as e:
        if gone(e):
            return None
        raise
    return found


async def mine(agent: Any, who: Who, number: int | None) -> Device | None:
    """Устройство своего профиля (переданное другу — тоже его); удерживаемое и чужое — `None`."""
    found = await device(agent, number)
    return found if found is not None and int(found.profile) == profile_of(who) else None


# ── карточка ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Card:
    device: DeviceView
    owner_limit: int                      # предел профиля-владельца: «в пределах лимита профиля»


async def card(agent: Any, device: int) -> Card | None:
    """Карточка устройства одной пачкой; устройства нет, оно чужое или не названо — `None`."""
    if not device:
        return None
    try:
        dev, use, parties, limit = await agent.batch(
            agent.devices.get.call(device), agent.traffic.of_device.call(device),
            agent.devices.parties.call(device), agent.traffic.owner_limit.call(device))
    except ApiError as e:
        if gone(e):
            return None
        raise
    return Card(view(dev, use, parties), int(limit))


async def own(agent: Any, who: Who, device: int) -> Card | None:
    """Карточка устройства своего профиля (переданное другу — тоже его); чужое, удерживаемое
    и несуществующее — `None`."""
    found = await card(agent, device)
    if found is None or found.device.client_id != profile_of(who):
        return None
    return found


def card_parts(found: Card, who: Who) -> tuple[str, Any]:
    """Карточка с точки зрения пользователя: своё — полная; своё переданное — имя, лимит,
    удаление; чужое, которое он держит, — карточка держателя."""
    dev, back = found.device, Menu(action="devices").pack()
    if dev.holder_client_id == profile_of(who):
        return texts.device_card_held(dev, found.owner_limit), kb.held_device_actions(dev, back)
    if dev.is_lent:
        return texts.device_card_lent(dev, found.owner_limit), kb.lent_out_device_actions(dev, back)
    return texts.device_card_own(dev, found.owner_limit), kb.device_actions(dev, is_admin=False, back_target=back)


async def card_screen(agent: Any, who: Who, device: int) -> tuple[str, Any] | None:
    """(текст, клавиатура) карточки своего или удерживаемого устройства; нет — `None`."""
    found = await card(agent, device)
    return None if found is None else card_parts(found, who)


# ── действия карточки ────────────────────────────────────────────────────────

def over_profile(error: ApiError) -> bool:
    """Отказ агента «предел устройства выше предела профиля»: предел профиля понизили между
    экраном и нажатием."""
    return error.name == "failed" and error.data.get("why") == OVER_PROFILE


async def put_limit(agent: Any, found: Card, gb_value: int) -> tuple[str, bool]:
    """Предел трафика устройства — не выше предела профиля-владельца: (итог, применено).

    Правило решает агент; бот сверяет заранее по пределу из карточки, чтобы сказать сразу, и
    теми же словами говорит отказ агента. Устройства уже нет — ничего, как прежде."""
    plimit = found.owner_limit
    new_b = gb_value * _BYTES_PER_GB
    if plimit and new_b > plimit:
        return texts.device_limit_over(plimit), False
    try:
        await agent.traffic.limit_device_put(found.device.id, new_b)
    except ApiError as e:
        if over_profile(e):
            return error_text(e), False
        if not gone(e):
            raise
    return texts.limit_note(int(found.device.traffic_limit), new_b, plimit), True


# отказы выдачи конфига, которые человек слышит строкой «Не удалось получить настройки: …»
_ISSUE_REFUSED: Final = frozenset({"no_device", "gateway", "later", "no_key"})


def issue_refused(error: ApiError) -> bool:
    """Отказ выдачи, о котором говорят строкой под главной: устройства нет, шлюз, ключа нет,
    гостевой экземпляр; служба хоста не ответила — «сервер не отвечает»."""
    return error.name == "unavailable" or (error.name == "failed" and error.data.get("why") in _ISSUE_REFUSED)


# ── список ───────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Listing:
    own: list[DeviceView]                 # свои — в порядке прежнего списка: шлюзы, затем по времени
    held: list[DeviceView]                # чужие, которые профиль держит, — в порядке передачи
    used: int                             # занято мест
    limit: int                            # предел мест (0 — без предела)
    name: str = ""                        # имя профиля: заголовок его списка у администратора


def _chunks(calls: list[Any]) -> list[list[Any]]:
    return [calls[i:i + MAX_BATCH] for i in range(0, len(calls), MAX_BATCH)]


async def listing(agent: Any, profile: int) -> Listing:
    """Свои и удерживаемые устройства профиля с местами (см. шапку: одна пачка или две)."""
    page, held, used, prof, uses = await agent.batch(
        agent.devices.list.call(profile, 0, PAGE), agent.devices.held.call(profile),
        agent.devices.count.call(profile), agent.users.get.call(profile), agent.traffic.of_devices.call(profile))
    mine: list[Device] = list(page.items)
    after = page.next
    while after is not None:                 # больше страницы — дочитать
        more = await agent.devices.list(profile, after, PAGE)
        mine += list(more.items)
        after = more.next
    usage: dict[int, DeviceUsage] = {int(u.device): u for u in uses}
    named = [d.id for d in mine if d.holder is not None] + [d.id for d in held]
    calls = [agent.devices.parties.call(d) for d in named] + [agent.traffic.of_device.call(d.id) for d in held]
    got: list[Any] = []
    for chunk in _chunks(calls):
        got += await agent.batch(*chunk)
    sides: dict[int, Parties] = {int(p.device): p for p in got[:len(named)]}
    usage.update({int(u.device): u for u in got[len(named):]})
    mine.sort(key=lambda d: (not d.gateway, str(d.created_at), int(d.id)))
    return Listing(own=[view(d, usage.get(int(d.id)), sides.get(int(d.id))) for d in mine],
                   held=[view(d, usage.get(int(d.id)), sides.get(int(d.id))) for d in held],
                   used=int(used), limit=int(prof.device_limit), name=prof.name)


def list_parts(found: Listing, who: Who, chat_id: int = 0) -> tuple[str, Any]:
    """(текст, клавиатура) «📱 Устройства»: счётчик мест, свои, затем удерживаемые."""
    page = paging.page_of(chat_id or account_of(who), "devices")
    return (texts.devices_header(found.used, found.limit, found.held),
            kb.client_devices(found.own, found.held, page=page, add=not found.limit or found.used < found.limit))


async def list_screen(agent: Any, who: Who, chat_id: int = 0) -> tuple[str, Any] | None:
    """(текст, клавиатура) «📱 Устройства» человека в чате; профиля нет — `None`."""
    profile = profile_of(who)
    if profile is None:
        return None
    return list_parts(await listing(agent, profile), who, chat_id)


__all__ = ["Card", "DeviceView", "Listing", "PAGE", "account_of", "card", "card_parts", "card_screen", "device",
           "gone", "issue_refused", "list_parts", "list_screen", "listing", "mine", "over_profile", "own", "profile_of",
           "put_limit", "view"]
