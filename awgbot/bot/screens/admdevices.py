"""admdevices.py — устройства глазами администратора: «📱 Мои устройства», устройства профиля,
карточка любого устройства, перенос, удаление — чтения у агента, сборка — здесь.

Устройство — вид пользовательских экранов (`bot/screens/devices.DeviceView`: прежние имена полей,
адрес в туннеле — для карточки администратора). Профиль-владелец — вид `Owner` с прежними именами,
которые читают тексты администратора: `name`, `is_service`, `device_limit` и `tg_id` — по нему
ссылка на профиль знает профиль администратора (у него карточки нет — простым текстом). Аккаунт
Telegram владельца — первая привязка Telegram его участника в ответе «стороны устройства», как
прежде номер аккаунта в записи профиля; где сторон нет (места профиля без устройства), его нет в
виде, а кому сказать о новом месте, называет `account` — по участникам-владельцам профиля.

Обходы агента. Карточка — две пачки: устройство, расход, стороны, предел профиля-владельца и
показ трафика через шлюзы; затем профиль-владелец и переданные ему устройства (номер владельца до
первой пачки не знать). Строка трафика через шлюзы — как прежде: трафик был — всегда; не было —
когда учёт включён и доступ владельцу разрешён (администратору — всегда; держателю — по
разрешению владельца переданных ему устройств: его профиль — третьей пачкой, только когда больше
решить нечем). Карточку устройства-шлюза (карточку слота) агент не рисует — `gateway` у карточки,
экран строит прежний слой.

Права — у агента; чужих устройств у администратора нет: несуществующее (`failed{no_device}`) —
«устройства нет», как прежде.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Device, Parties, Party
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.common import idwire
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts
from awgbot.bot.callbacks import ClientCB, Menu
from awgbot.bot.screens import devices as dv
from awgbot.proto.errors import ApiError

PAGE: Final = 200               # профилей за одно чтение перечня
_CHAT: Final = "telegram"       # поставщик, чья привязка — аккаунт владельца


@dataclass(frozen=True)
class Owner:
    """Профиль-владелец полями, которые читают тексты администратора (см. шапку)."""
    id: int
    name: str
    is_service: int
    device_limit: int
    admin: bool = False
    tg_id: int | None = None


def owner_of(profile: Profile, party: Party | None = None) -> Owner:
    """Вид профиля из ответа `users.get`; `party` — сторона устройства (аккаунт владельца)."""
    chat = next((b for b in party.bindings if b.provider == _CHAT), None) if party is not None else None
    tg = idwire.account(chat.subject) if chat is not None else None
    return Owner(id=int(profile.id), name=profile.name, is_service=int(profile.service),
                 device_limit=int(profile.device_limit), admin=bool(profile.admin), tg_id=tg)


def no_profile(error: ApiError) -> bool:
    return error.name == "failed" and error.data.get("why") == NO_PROFILE


async def own_profile(agent: Any, who: Who) -> int | None:
    """Свой профиль администратора: из ответа «кто я», иначе — профиль администратора у агента
    (его заводит агент на старте); нет — `None`."""
    if who.profile is not None:
        return int(who.profile)
    found: Profile | None = await agent.users.admin()
    return None if found is None else int(found.id)


async def account(agent: Any, profile: int) -> int | None:
    """Аккаунт Telegram владельца профиля, где устройства, по которому его назвать, нет (место под
    новое): первая привязка Telegram участника-владельца, как у стороны устройства; профиль без
    участника (приглашение не предъявлено) — `None`."""
    for found in await agent.users.recipients([int(profile)], True):
        if int(profile) in found.owns:
            chat = next((b for b in found.bindings if b.provider == _CHAT), None)
            return idwire.account(chat.subject) if chat is not None else None
    return None


async def seats(agent: Any, profile: int) -> tuple[int, int, Profile] | None:
    """(занято, предел, профиль) одной пачкой; профиля нет — `None`."""
    try:
        used, prof = await agent.batch(agent.devices.count.call(profile), agent.users.get.call(profile))
    except ApiError as e:
        if no_profile(e):
            return None
        raise
    return int(used), int(prof.device_limit), prof


# ── списки ───────────────────────────────────────────────────────────────────

async def own_parts(agent: Any, profile: int, chat_id: int) -> tuple[str, Any]:
    """«📱 Мои устройства» (шлюзы вверху, добавить — пока есть место)."""
    found = await dv.listing(agent, profile)
    return (texts.my_devices_header(len(found.own), found.limit),
            kb.admin_devices(found.own, page=paging.page_of(chat_id, "devices"),
                             can_add=not found.limit or found.used < found.limit))


async def own_screen(agent: Any, who: Who, chat_id: int) -> tuple[str, Any] | None:
    profile = await own_profile(agent, who)
    return None if profile is None else await own_parts(agent, profile, chat_id)


async def profile_parts(agent: Any, profile: int, chat_id: int) -> tuple[str, Any] | None:
    """Устройства профиля отдельным экраном (когда в карточку не влезли); профиля нет — `None`."""
    try:
        found = await dv.listing(agent, profile)
    except ApiError as e:
        if no_profile(e):
            return None
        raise
    return (texts.client_devices_header(found, found.used, found.limit),
            kb.admin_client_device_list(found.own, profile, page=paging.page_of(chat_id, "clidevs", profile)))


# ── карточка ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AdminCard:
    device: dv.DeviceView
    owner: Owner | None                   # у устройства-шлюза не читается
    owner_limit: int                      # предел профиля-владельца: «лимит профиля»
    rf: tuple[int, int] | None            # трафик через шлюзы за месяц, если строка положена
    gateway: bool


async def _routing_allowed(agent: Any, owner: Profile, held: list[Device]) -> bool:
    """Доступ через шлюзы владельцу разрешён: администратору — всегда, остальным — по флагу профиля;
    держателю чужих устройств — по разрешению их владельца."""
    if owner.admin or owner.routing:
        return True
    donors = sorted({int(d.profile) for d in held})
    if not donors:
        return False
    found: list[Profile] = await agent.batch(*[agent.users.get.call(p) for p in donors])
    return any(p.admin or p.routing for p in found)


async def card(agent: Any, device: int) -> AdminCard | None:
    """Карточка устройства у администратора (см. шапку: две пачки); нет его — `None`."""
    if not device:
        return None
    try:
        dev, use, parties, limit, shown = await agent.batch(
            agent.devices.get.call(device), agent.traffic.of_device.call(device),
            agent.devices.parties.call(device), agent.traffic.owner_limit.call(device), agent.traffic.rf_shown.call())
    except ApiError as e:
        if dv.gone(e):
            return None
        raise
    found: Device = dev
    sides: Parties = parties
    view = dv.view(found, use, sides)
    if found.gateway:
        return AdminCard(view, None, int(limit), None, True)
    try:
        owner, held = await agent.batch(agent.users.get.call(found.profile), agent.devices.held.call(found.profile))
    except ApiError as e:
        if no_profile(e):
            return None
        raise
    rx, tx = int(use.rf_month.rx), int(use.rf_month.tx)
    visible = rx + tx > 0 or (bool(shown.enabled) and await _routing_allowed(agent, owner, list(held)))
    return AdminCard(view, owner_of(owner, sides.owner), int(limit), (rx, tx) if visible else None, False)


def back_target(owner: Owner) -> str:
    """«Назад» — по принадлежности устройства: без профиля, свои, профиль."""
    if owner.is_service:
        return Menu(action="unassigned").pack()
    if owner.admin:
        return Menu(action="devices").pack()
    return ClientCB(action="open", client_id=owner.id).pack()


def card_parts(found: AdminCard, bot_username: str) -> tuple[str, Any]:
    """(текст, клавиатура) карточки устройства — не шлюза — у администратора."""
    owner = found.owner
    assert owner is not None, "карточку устройства-шлюза строит прежний слой"
    text = texts.admin_device_card(found.device, None if owner.is_service else owner, rf=found.rf,
                                   profile_limit_bytes=found.owner_limit, bot_username=bot_username)
    return text, kb.device_actions(found.device, is_admin=True, back_target=back_target(owner))


# ── перенос и удаление ───────────────────────────────────────────────────────

async def _profiles(agent: Any) -> list[Profile]:
    out: list[Profile] = []
    after = 0
    while True:
        page = await agent.users.list(after, PAGE)
        out += list(page.items)
        if page.next is None:
            return out
        after = int(page.next)


def _nocase(name: str) -> str:
    """Порядок списка профилей прежнего экрана: имя без учёта регистра только латиницы."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in name)


async def targets(agent: Any, exclude: int) -> list[Owner]:
    """Профили, куда можно перенести устройство: владельцы (не держатели), кроме нынешнего, по имени."""
    owners = [p for p in await _profiles(agent) if p.kind == "owner" and int(p.id) != int(exclude)]
    owners.sort(key=lambda p: (_nocase(p.name), int(p.id)))
    return [owner_of(p) for p in owners]


@dataclass(frozen=True)
class Side:
    """Устройство и его владелец — для вопросов переноса и удаления."""
    device: dv.DeviceView
    owner: Owner
    used: int                             # занято мест у владельца


async def side(agent: Any, device: int) -> Side | None:
    """Устройство и владелец (две пачки); устройства нет — `None`."""
    if not device:
        return None
    try:
        dev, parties = await agent.batch(agent.devices.get.call(device), agent.devices.parties.call(device))
    except ApiError as e:
        if dv.gone(e):
            return None
        raise
    found: Device = dev
    prof, used = await agent.batch(agent.users.get.call(found.profile), agent.devices.count.call(found.profile))
    return Side(dv.view(found, None, parties), owner_of(prof, parties.owner), int(used))


__all__ = ["AdminCard", "Owner", "PAGE", "Side", "account", "back_target", "card", "card_parts", "no_profile", "own_parts",
           "own_profile", "own_screen", "owner_of", "profile_parts", "seats", "side", "targets"]
