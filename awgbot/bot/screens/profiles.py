"""profiles.py — экраны профиля у администратора: чтения у агента, сборка — здесь.

«✏️ Изменить», приглашения к лимитам и периоду, продление, снятие паузы, блокировка, удаление.
Тексты и клавиатуры читают профиль по прежним именам полей (`period_end`, `traffic_limit`,
`grace_pending_cut`, `pause_active_since` …): вид профиля (`Profile`) — вид пользователя
(`screens/profile.py`) из тех же трёх ответов агента и отметка «это профиль администратора» из
ответа модуля профилей (`admin`). По ней имя профиля администратора в тексте — не ссылка (его
карточки нет), как прежде.

Обходы агента. Экран — одна пачка: профиль, срок, трафик месяца и то, что экрану нужно сверх
(занятые места, остаток срока, устройства). Удаление со своими переданными — вторая пачка:
стороны переданных устройств (их номеров до первой не знать); блокировка устройства — вторая:
профиль владельца.

Права — у агента: профиля нет — `failed{no_profile}`, нажал не администратор — `denied`; экран
для обоих один — «профиля нет», как прежде.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Final

from awgbot.agent.devices.model import Device, Parties
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users.model import NO_PROFILE
from awgbot.agent.users.model import Profile as Owned
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens.profile import ProfileView, view as profile_view
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_BATCH

_DAY: Final = 86400                 # секунд в сутках: долг отсрочки — днями


@dataclass(frozen=True)
class Profile(ProfileView):
    """Профиль глазами администратора: поля вида пользователя и `admin` — профиль самого
    администратора (см. шапку)."""
    admin: bool = False


def gone(error: ApiError) -> bool:
    """Отказ, после которого профиля для этого экрана нет: не администратор или профиля не стало."""
    return error.name == "denied" or (error.name == "failed" and error.data.get("why") == NO_PROFILE)


def view_of(owned: Owned, sub: Sub, usage: Usage) -> Profile:
    """Вид профиля из ответов `users.get`, `subscription.get`, `traffic.month` одного профиля."""
    base = profile_view(owned, sub, usage)
    return Profile(**{f.name: getattr(base, f.name) for f in fields(base)}, admin=bool(owned.admin))


async def read(agent: Any, number: int | None, *extra: Any) -> list[Any] | None:
    """Вид профиля и ответы чтений `extra` одной пачкой (`[вид, *ответы]`); профиля нет, он не
    назван или нажал не администратор — `None`."""
    if not number:
        return None
    number = int(number)
    try:
        got = await agent.batch(agent.users.get.call(number), agent.subscription.get.call(number),
                                agent.traffic.month.call(number), *extra)
    except ApiError as e:
        if gone(e):
            return None
        raise
    return [view_of(got[0], got[1], got[2]), *got[3:]]


async def profile(agent: Any, number: int | None) -> Profile | None:
    """Вид профиля одной пачкой; нет — `None`."""
    got = await read(agent, number)
    return None if got is None else got[0]


async def bot_name(bot: Any) -> str:
    """Имя бота для ссылок на карточку в тексте (`/start cl-<номер>`); не узнать — без ссылок,
    как прежде при неизвестном имени."""
    if bot is None:
        return ""
    try:
        me = await bot.me()
    except Exception:                                  # noqa: BLE001 — имени нет: текст без ссылок
        return ""
    return str(getattr(me, "username", "") or "")


# ── «✏️ Изменить» и приглашения к вводу ─────────────────────────────────────

def edit_parts(found: Profile) -> tuple[str, Any]:
    return texts.client_edit_text(found), kb.client_edit_kb(found.id)


async def edit_screen(agent: Any, number: int | None) -> tuple[str, Any] | None:
    """(текст, клавиатура) «✏️ Изменить» профиля; нет — `None`."""
    found = await profile(agent, number)
    return None if found is None else edit_parts(found)


async def with_seats(agent: Any, number: int | None) -> tuple[Profile, int] | None:
    """Профиль и занятые им места — одной пачкой; нет — `None`."""
    if not number:
        return None
    got = await read(agent, number, agent.devices.count.call(int(number)))
    return None if got is None else (got[0], int(got[1]))


def limit_parts(found: Profile, used: int, notify: bool = True) -> tuple[str, Any]:
    return texts.devs_limit_prompt(found, used), kb.devs_limit_kb(found.id, notify)


def traffic_parts(found: Profile, notify: bool = True) -> tuple[str, Any]:
    return texts.traffic_limit_prompt(found), kb.traffic_limit_kb(found.id, notify)


def period_parts(found: Profile, *, end: bool, notify: bool = True) -> tuple[str, Any]:
    prompt = texts.period_end_prompt(found) if end else texts.period_start_prompt(found)
    return prompt, kb.period_input_kb(found.id, end=end, notify=notify)


# ── продление и снятие паузы ─────────────────────────────────────────────────

@dataclass(frozen=True)
class Credit:
    """Счёт приостановки после оплаты периода — полями, которые читает след продления (`added`)."""
    kind: str
    before: int
    after: int
    cap: int
    reason: str

    @property
    def added(self) -> int:
        return self.after - self.before


def credit(c: Any) -> Credit | None:
    """Счёт приостановки из ответа продления (`Extended.credit`)."""
    return None if c is None else Credit(str(c.kind), int(c.before), int(c.after), int(c.cap), str(c.reason))


def extend_parts(found: Profile, remaining: int, kinds: Any, bot: str, *, keep: bool = True, notify: bool = True,
                 cancel_to: Any = None) -> tuple[str, Any]:
    """Экран продления. `kinds` — какие сроки продление сейчас даст профилю: перечень агента
    (`subscription.extend_kinds`), экран его только рисует. Подписке без конца периода текст
    говорит «бессрочная — срок задаётся в «✏️ Изменить»» (так же он говорит и на открытой
    приостановке: конец на её время пуст) — под таким текстом кнопок срока нет."""
    if not found.period_end:
        return texts.extend_text(found, 0, bot, keep=keep), kb.extend_forever_kb(found.id)
    cut_days = int(found.grace_pending_cut) // _DAY     # показ: сколько дней отсрочки вычтется
    return (texts.extend_text(found, cut_days, bot, keep=keep),
            kb.period_kb("extend", found.id, kinds=kinds, keep=keep, has_remainder=remaining > 0,
                         cancel_cb=cancel_to, notify=notify))


def extend_reads(agent: Any, number: int) -> list[Any]:
    """Чтения экрана продления сверх вида профиля: остаток срока и сроки, которые продление даст."""
    return [agent.subscription.remaining.call(int(number)), agent.subscription.extend_kinds.call(int(number))]


async def extend_screen(agent: Any, number: int | None, bot: str, *, keep: bool = True, notify: bool = True,
                        cancel_to: Any = None) -> tuple[str, Any] | None:
    """Экран продления одной пачкой (профиль, остаток срока, сроки продления); профиля нет — `None`."""
    if not number:
        return None
    got = await read(agent, number, *extend_reads(agent, int(number)))
    if got is None:
        return None
    return extend_parts(got[0], int(got[1]), got[2], bot, keep=keep, notify=notify, cancel_to=cancel_to)


def resume_parts(found: Profile, bot: str, notify: bool = True) -> tuple[str, Any]:
    return texts.resume_ask(found, bot), kb.resume_pause_kb(found.id, notify)


# ── удаление ─────────────────────────────────────────────────────────────────

async def delete_screen(agent: Any, number: int | None) -> tuple[str, Any] | None:
    """(текст, клавиатура) «🗑 Удалить профиль?» — устройства и держатели переданных (см. шапку:
    одна пачка или две); профиля нет — `None`."""
    if not number:
        return None
    number = int(number)
    got = await read(agent, number, agent.devices.list.call(number, 0, dv.PAGE))
    if got is None:
        return None
    found, page = got[0], got[1]
    mine: list[Device] = list(page.items)
    after = page.next
    while after is not None:                 # больше страницы — дочитать
        more = await agent.devices.list(number, after, dv.PAGE)
        mine += list(more.items)
        after = more.next
    lent = [d.id for d in mine if d.holder is not None]
    sides: dict[int, Parties] = {}
    for i in range(0, len(lent), MAX_BATCH):
        for p in await agent.batch(*(agent.devices.parties.call(d) for d in lent[i:i + MAX_BATCH])):
            sides[int(p.device)] = p
    mine.sort(key=lambda d: (not d.gateway, str(d.created_at), int(d.id)))
    devices = [dv.view(d, None, sides.get(int(d.id))) for d in mine]
    return (texts.client_delete_ask(found, devices, [d for d in devices if d.is_lent]),
            kb.client_delete_confirm(found.id))


# ── блокировка устройства ────────────────────────────────────────────────────

async def device_owner(agent: Any, device: int | None) -> tuple[Device, Owned | None] | None:
    """Устройство и профиль его владельца (служебный и пропавший — `None`); устройства нет —
    `None` целиком."""
    dev = await dv.device(agent, device)
    if dev is None:
        return None
    try:
        owner: Owned = await agent.users.get(int(dev.profile))
    except ApiError as e:
        if not gone(e):
            raise
        return dev, None
    return dev, None if owner.service else owner


__all__ = ["Credit", "Profile", "bot_name", "credit", "delete_screen", "device_owner", "edit_parts", "edit_screen",
           "extend_parts", "extend_screen", "gone", "limit_parts", "period_parts", "profile", "read", "resume_parts",
           "traffic_parts", "view_of", "with_seats"]
