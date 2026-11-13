"""counters.py — экраны за счётчиками главной администратора: «📶 Онлайн», «🟡 Истекают», «📊 Трафик» по
профилям и по устройствам профиля; чтения у агента, сборка — здесь.

Тексты и клавиатуры списков читают профиль и устройство по прежним именам полей (`name`, `period_end`,
`is_service`, `address`, `block_reason`, `last_handshake` …): виды ниже собираются из ответов агента и
отдают те же значения под теми же именами, поэтому текст печатает прежние байты. Профиль администратора
вид называет сам (`admin`): ссылка на профиль печатает его простым текстом, как прежде.

Обходы агента. «Онлайн» — записи на связи, затем пачка их устройств и профилей: номеров до
первой не знать. «Истекают» — так же: перечень, затем профили и их сроки.
«Трафик» по профилям — одна пачка: месяц каждого владельца, профили, итог месяца и показ трафика через
шлюзы. По устройствам профиля — одна пачка. Запись, которой между двумя пачками не стало, выпадает из
списка: прежний список собирался одним чтением и её бы не увидел.

Строка трафика через шлюзы под записью печатается, только когда она ненулевая, а ненулевая положена
всякому профилю и устройству, кроме устройства в слоте шлюза. Поэтому разрешения РФ-доступа этим
экранам не нужны; устройство в слоте шлюза строки не получает и при ненулевом трафике — как прежде.

Страница списка — по чату того, кто смотрит: второй аккаунт администратора листает свою.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Iterable

from awgbot.agent.access.model import Who
from awgbot.agent.blocks.model import mask_of
from awgbot.agent.devices.model import NO_DEVICE, Device
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts
from awgbot.bot.screens.devices import PAGE, Friend, account_of, view
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_BATCH
from awgbot.render import timeutil

_GONE: Final = frozenset({NO_DEVICE, NO_PROFILE})


@dataclass(frozen=True)
class Person:
    """Профиль в строке списка — полями с прежними именами."""
    id: int
    name: str
    is_service: int = 0
    admin: bool = False                   # профиль администратора: ссылкой на карточку не печатается
    period_end: str | None = None


@dataclass(frozen=True)
class OnlineDevice:
    """Запись устройства на связи — полями с прежними именами; рукопожатие — её собственное."""
    id: int
    name: str
    address: str
    is_gateway: bool
    block_reason: int                     # маска причин блокировки, как в базе
    handover: bool                        # выпущен код передачи и ещё не предъявлен
    last_handshake: int | None            # unix
    online: bool                          # на связи по часам на момент чтения — ответ агента: значок строки

    @property
    def friend(self) -> Friend | None:
        return Friend() if self.handover else None


def person(profile: Profile, period_end: str | None = None) -> Person:
    return Person(id=int(profile.id), name=profile.name, is_service=int(profile.service), admin=bool(profile.admin),
                  period_end=period_end)


def page_of(who: Who | None, chat_id: int, screen: str, ref: int = 0) -> int:
    """Страница списка, на которой смотрящий был: по его чату (вне чата — по его аккаунту)."""
    return paging.page_of(chat_id or (account_of(who) if who is not None else 0), screen, ref)


def _gone(error: ApiError) -> bool:
    return error.name == "denied" or (error.name == "failed" and error.data.get("why") in _GONE)


async def reads(agent: Any, calls: Iterable[Any]) -> list[Any]:
    """Чтения пачками по пределу провода; чтение объекта, которого уже нет, — `None` на его месте,
    прочие отказы — наверх."""
    todo = list(calls)
    out: list[Any] = []
    for i in range(0, len(todo), MAX_BATCH):
        for got in await agent.batch(*todo[i:i + MAX_BATCH], partial=True):
            if isinstance(got, ApiError):
                if not _gone(got):
                    raise got
                got = None
            out.append(got)
    return out


def _unix(moment: str | None) -> int | None:
    return None if not moment else int(datetime.fromisoformat(moment).timestamp())


# ── онлайн ───────────────────────────────────────────────────────────────────

async def online_rows(agent: Any) -> list[tuple[OnlineDevice, Person | None]]:
    """[(запись, профиль)] на связи: шлюзы — вверху, дальше по имени профиля и устройства (у служебного
    профиля — его имя, хоть строка и говорит «без профиля»)."""
    rows = await agent.traffic.online()
    profiles = sorted({int(r.profile) for r in rows})
    got = await reads(agent, [agent.devices.get.call(r.device) for r in rows]
                      + [agent.users.get.call(p) for p in profiles])
    people = {p: person(found) for p, found in zip(profiles, got[len(rows):]) if found is not None}
    out: list[tuple[OnlineDevice, Person | None]] = []
    for row, dev in zip(rows, got[:len(rows)]):
        if dev is None:
            continue
        out.append((OnlineDevice(id=int(dev.id), name=dev.name, address=str(dev.address), is_gateway=bool(dev.gateway),
                                 block_reason=mask_of(list(dev.blocked)), handover=bool(dev.handover),
                                 last_handshake=_unix(row.last_handshake), online=bool(row.online)),
                    people.get(int(row.profile))))
    out.sort(key=lambda r: (0 if r[0].is_gateway else 1, (r[1].name if r[1] is not None else "").lower(),
                            r[0].name.lower()))
    return out


async def online_screen(agent: Any, who: Who | None, chat_id: int, bot_username: str) -> tuple[str, Any]:
    """Живой экран: последней строкой — «обновлено в … 🔄» ссылкой на самого себя (/start online
    перерисовывает экран на месте, с той же страницы)."""
    rows = await online_rows(agent)
    refreshed = texts.refreshed_line(bot_username, texts.ONLINE_PAYLOAD, timeutil.now())
    pg = texts.online_devices_page(rows, bot_username, refreshed=refreshed, page=page_of(who, chat_id, "online"))
    return pg.text, kb.online_devices_kb(pg)


# ── истекают ─────────────────────────────────────────────────────────────────

async def expiring_rows(agent: Any) -> list[tuple[Person, int]]:
    """[(профиль, секунд до конца)] — ближайшие сверху; профиль, которого уже нет, выпадает."""
    rows = await agent.subscription.expiring()
    got = await reads(agent, [agent.users.get.call(r.profile) for r in rows]
                      + [agent.subscription.get.call(r.profile) for r in rows])
    out: list[tuple[Person, int]] = []
    for row, found, sub in zip(rows, got[:len(rows)], got[len(rows):]):
        if found is not None and sub is not None:
            out.append((person(found, sub.end), int(row.left_s)))
    return out


async def expiring_screen(agent: Any, who: Who | None, chat_id: int, bot_username: str) -> tuple[str, Any]:
    rows = await expiring_rows(agent)
    pg = texts.expiring_page(rows, bot_username, page=page_of(who, chat_id, "expiring"))
    return pg.text, kb.expiring_kb(rows, pg)


# ── трафик ───────────────────────────────────────────────────────────────────

async def _all_profiles(agent: Any, first: Any) -> dict[int, Profile]:
    """Профили по номеру: первая страница перечня уже прочитана, остальные — дочитать."""
    found: list[Profile] = list(first.items)
    after = first.next
    while after is not None:
        more = await agent.users.list(after, PAGE)
        found += list(more.items)
        after = more.next
    return {int(p.id): p for p in found}


async def traffic_profiles_screen(agent: Any, who: Who | None, chat_id: int, bot_username: str) -> tuple[str, Any]:
    """«📊 Трафик за <месяц>»: итог сервера, трафик через шлюзы и «вне профилей» под шапкой, профили —
    по убыванию трафика (при равенстве — порядок списка администратора)."""
    months, first, total, shown = await agent.batch(
        agent.traffic.months.call(), agent.users.list.call(0, PAGE), agent.traffic.month_total.call(),
        agent.traffic.rf_shown.call())
    names = await _all_profiles(agent, first)
    rows = [(person(names[int(m.profile)]), int(m.month.rx), int(m.month.tx), (int(m.rf_month.rx), int(m.rf_month.tx)))
            for m in months if int(m.profile) in names]
    rows.sort(key=lambda r: -(r[1] + r[2]))
    server = total.rf_server
    rf_total = (int(server.rx), int(server.tx)) if shown.visible else None
    # «вне профилей» — итог сервера минус сумма по устройствам: удалённые устройства и первые минуты новых
    outside = max(0, int(server.rx) + int(server.tx) - int(total.rf_devices.rx) - int(total.rf_devices.tx))
    pg = texts.traffic_profiles_page(rows, bot_username, (int(total.month.rx), int(total.month.tx)), rf_total=rf_total,
                                     outside=outside, page=page_of(who, chat_id, "traffic"))
    return pg.text, kb.traffic_profiles_kb(pg)


async def traffic_devices_screen(agent: Any, who: Who | None, profile: int, chat_id: int,
                                 bot_username: str) -> tuple[str, Any] | None:
    """Трафик профиля по устройствам; профиля нет — `None`."""
    try:
        prof, first, uses, usage = await agent.batch(
            agent.users.get.call(profile), agent.devices.list.call(profile, 0, PAGE),
            agent.traffic.of_devices.call(profile), agent.traffic.month.call(profile))
    except ApiError as e:
        if _gone(e):
            return None
        raise
    devices: list[Device] = list(first.items)
    after = first.next
    while after is not None:                 # больше страницы — дочитать
        more = await agent.devices.list(profile, after, PAGE)
        devices += list(more.items)
        after = more.next
    devices.sort(key=lambda d: (not d.gateway, str(d.created_at), int(d.id)))
    usage_of: dict[int, DeviceUsage] = {int(u.device): u for u in uses}
    rows = []
    for d in devices:
        use = usage_of.get(int(d.id))
        dev = view(d, use)
        rf = None if dev.is_gateway or use is None else (int(use.rf_month.rx), int(use.rf_month.tx))
        rows.append((dev, dev.traffic_rx_month, dev.traffic_tx_month, rf))
    month = usage.month
    pg = texts.traffic_devices_page(person(prof), rows, (int(month.rx), int(month.tx)),
                                    rf_total=(int(usage.rf_month.rx), int(usage.rf_month.tx)),
                                    bot_username=bot_username, page=page_of(who, chat_id, "traffic_dev", profile))
    return pg.text, kb.traffic_devices_kb(pg, profile)


__all__ = ["OnlineDevice", "Person", "expiring_rows", "expiring_screen", "online_rows", "online_screen", "page_of",
           "person", "reads", "traffic_devices_screen", "traffic_profiles_screen"]
