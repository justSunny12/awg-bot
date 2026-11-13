"""profcard.py — «👥 Профили» и карточка профиля у администратора: чтения у агента, сборка — здесь.

Текст карточки и клавиатуры читают профиль по прежним именам полей: вид карточки (`Card`) — вид профиля
экранов администратора (`screens/profiles.Profile`) и то, чего в нём нет: аккаунт Telegram профиля
(первая привязка Telegram его участника — как прежде номер аккаунта в записи профиля) и отметка «о
скором конце уже предупреждали» под прежним именем `notified_thresholds`. Данные карточки — словарь с
прежними ключами (`client`, `devices`, `traffic`, `online`, `progress`, `rt_visible`, `rt_counts`, `rf`).

Обходы агента. Карточка — одна пачка: профиль, срок, расход месяца, отметка, привязки участника,
устройства и их расход, записи на связи, показ трафика через шлюзы, переданные профилю устройства,
РФ-доступ глазами экранов профиля и, когда у сборки есть переезд, его состояние и готовность профиля;
вторая — только если она нужна: стороны устройств, переданных другу (имя держателя на кнопке), и
профили владельцев переданных профилю устройств (разрешение на трафик через шлюзы — у них). Список —
перечень профилей вместе с записями на связи, затем сроки всех профилей списка пачками по пределу
провода.

Строка трафика через шлюзы — как прежде: трафик был — всегда; не было — когда учёт включён и доступ
профилю разрешён (флагом профиля, а держателю чужих устройств — флагом их владельца или тем, что
владелец — администратор). «Онлайн» — у профиля есть запись на связи.

Права — у агента: профиля нет — `failed{no_profile}`, нажал не администратор — `denied`; экран для
обоих один — «профиля нет», как прежде.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Final

from awgbot.agent.blocks.model import mask_of
from awgbot.agent.devices.model import Device, Parties
from awgbot.agent.traffic.model import DeviceUsage
from awgbot.agent.users.model import Profile as Owned, Recipient
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import profiles as pf
from awgbot.bot.screens.profiles import Profile as AdminProfile
from awgbot.common import idwire
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_BATCH

PAGE: Final = 200               # профилей за одно чтение перечня
_CHAT: Final = "telegram"       # поставщик, чья привязка — ссылка на человека в карточке


@dataclass(frozen=True)
class Card(AdminProfile):
    """Профиль в карточке: поля вида профиля администратора и аккаунт с отметкой (см. шапку)."""
    tg_id: int | None = None
    tg_username: str = ""
    notified_thresholds: bool = False


@dataclass(frozen=True)
class Row:
    """Профиль в строке списка — полями, которые читает значок состояния."""
    id: int
    name: str
    block_reason: int
    activation_status: str
    period_end: str | None
    status: str


def _nocase(name: str) -> str:
    """Порядок прежнего списка профилей: имя без учёта регистра только латиницы."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in name)


def _chunks(calls: list[Any]) -> list[list[Any]]:
    return [calls[i:i + MAX_BATCH] for i in range(0, len(calls), MAX_BATCH)]


async def _rest(agent: Any, first: Any) -> list[Owned]:
    """Профили перечня: первая страница уже прочитана, остальные — дочитать."""
    found: list[Owned] = list(first.items)
    after = first.next
    while after is not None:
        more = await agent.users.list(after, PAGE)
        found += list(more.items)
        after = more.next
    return found


# ── список ───────────────────────────────────────────────────────────────────

async def rows(agent: Any) -> tuple[list[Row], set[int]]:
    """Профили-владельцы списка администратора (без служебного, держателей и своего профиля) по имени
    и номера профилей, у которых есть запись на связи."""
    first, online = await agent.batch(agent.users.list.call(0, PAGE), agent.traffic.online.call())
    owners = [p for p in await _rest(agent, first) if p.kind == "owner" and not p.service and not p.admin]
    owners.sort(key=lambda p: (_nocase(p.name), int(p.id)))
    subs: list[Any] = []
    for chunk in _chunks([agent.subscription.get.call(p.id) for p in owners]):
        subs += await agent.batch(*chunk, partial=True)
    out: list[Row] = []
    for p, sub in zip(owners, subs):
        if isinstance(sub, ApiError):
            if not pf.gone(sub):
                raise sub
            continue                     # профиля не стало между чтениями — прежний список его бы не увидел
        out.append(Row(id=int(p.id), name=p.name, block_reason=mask_of(list(p.blocked)), activation_status=p.state,
                       period_end=sub.end, status=sub.status))
    return out, {int(r.profile) for r in online}


async def list_screen(agent: Any, chat_id: int) -> tuple[str, Any]:
    """(текст, клавиатура) «👥 Профили»: шапка с числом профилей и сколько из них на связи."""
    found, online = await rows(agent)
    n_online = sum(1 for r in found if r.id in online)
    return (texts.profiles_header(len(found), n_online),
            kb.admin_clients(found, online, page=paging.page_of(chat_id, "clients")))


# ── карточка ─────────────────────────────────────────────────────────────────

def _account(recipients: list[Recipient], profile: int) -> tuple[int | None, str]:
    """(номер аккаунта, короткое имя) — первая привязка Telegram участника профиля; нет — пусто."""
    for r in recipients:
        if profile in r.owns:
            chat = next((b for b in r.bindings if b.provider == _CHAT), None)
            if chat is not None:
                return idwire.account(chat.subject), str(chat.handle or "")
    return None, ""


async def card_data(agent: Any, number: int | None) -> dict[str, Any] | None:
    """Данные карточки прежними ключами (см. шапку: одна пачка или две); профиля нет, он не назван или
    нажал не администратор — `None`."""
    if not number:
        return None
    p = int(number)
    migration = "migration" in agent.caps
    calls = [agent.users.get.call(p), agent.subscription.get.call(p), agent.traffic.month.call(p),
             agent.subscription.warned.call(p), agent.users.recipients.call([p], True),
             agent.devices.list.call(p, 0, dv.PAGE), agent.traffic.of_devices.call(p), agent.traffic.online.call(),
             agent.traffic.rf_shown.call(), agent.devices.held.call(p), agent.routing.shown.call(p)]
    if migration:
        calls += [agent.migration.state.call(), agent.migration.profile_progress.call(p)]
    try:
        got = await agent.batch(*calls)
    except ApiError as e:
        if pf.gone(e):
            return None
        raise
    owned, sub, usage, warned, recipients, page, uses, online, shown, held, rt = got[:11]
    mine: list[Device] = list(page.items)
    after = page.next
    while after is not None:                 # больше страницы — дочитать
        more = await agent.devices.list(p, after, dv.PAGE)
        mine += list(more.items)
        after = more.next
    lent = [int(d.id) for d in mine if d.holder is not None]
    donors = sorted({int(d.profile) for d in held}) if not (owned.admin or owned.routing) else []
    second = [agent.devices.parties.call(d) for d in lent] + [agent.users.get.call(d) for d in donors]
    more_got: list[Any] = []
    for chunk in _chunks(second):
        more_got += await agent.batch(*chunk)
    sides: dict[int, Parties] = {int(s.device): s for s in more_got[:len(lent)]}
    owners: list[Owned] = list(more_got[len(lent):])
    usage_of: dict[int, DeviceUsage] = {int(u.device): u for u in uses}
    mine.sort(key=lambda d: (not d.gateway, str(d.created_at), int(d.id)))
    devices = [dv.view(d, usage_of.get(int(d.id)), sides.get(int(d.id))) for d in mine]
    base = pf.view_of(owned, sub, usage)
    tg_id, handle = _account(list(recipients), p)
    client = Card(**{f.name: getattr(base, f.name) for f in fields(base)}, tg_id=tg_id, tg_username=handle,
                  notified_thresholds=bool(warned))
    rx, tx = int(usage.rf_month.rx), int(usage.rf_month.tx)
    allowed = owned.admin or owned.routing or any(o.admin or o.routing for o in owners)
    progress = None
    if migration and got[11].stage == "running":
        pp = got[12]
        progress = (int(pp.moved), int(pp.live), int(pp.visible))
    data: dict[str, Any] = {
        "client": client, "devices": devices,
        "traffic": {"rx_month": int(usage.month.rx), "tx_month": int(usage.month.tx)},
        "online": any(int(r.profile) == p for r in online),
        "progress": progress, "rt_visible": bool(rt.visible),
        "rf": (rx, tx) if rx + tx > 0 or (bool(shown.enabled) and allowed) else None,
    }
    if rt.visible:
        data["rt_counts"] = (int(rt.on), int(rt.total))
    return data


def card_parts(data: dict[str, Any], bot_username: str) -> tuple[str, Any]:
    """(текст, клавиатура) карточки профиля из данных `card_data`."""
    return (texts.admin_client_card(data, bot_username),
            kb.admin_client_actions(data["client"], data["devices"], routing_visible=data["rt_visible"]))


__all__ = ["Card", "PAGE", "Row", "card_data", "card_parts", "list_screen", "rows"]
