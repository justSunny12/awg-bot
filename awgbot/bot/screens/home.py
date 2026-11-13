"""home.py — главная пользователя и «💳 Подписка»: чтения у агента, сборка — здесь.

Тексты экранов читают профиль по прежним именам полей (`period_end`, `pause_mode`,
`notified_thresholds` …). Вид (`Subject`) — вид профиля входа (bot/screens/profile.py) и
отметка «о скором конце уже предупреждали»: тексту она нужна только как «есть или нет»
(«🟡 истекает» вместо «до …»), и он читает её прежним именем.

Обходы агента. «💳 Подписка» — одна пачка: профиль, срок, расход месяца, отметка
предупреждения, РФ-доступ профиля (`routing.shown`). Главная — та же пачка и ещё живость
сервера, занятые места и удерживаемые устройства; держит профиль чужие — вторая пачка, стороны
первого удерживаемого: по ним хвост «(+1 от профиля Вася)», а его номера до первой пачки не знать.

РФ-доступ прежними именами и имя бота для ссылок — bot/screens/homebridge.py.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Final

from awgbot.agent.access.model import Who
from awgbot.agent.blocks.model import BITS
from awgbot.agent.devices.model import Device
from awgbot.agent.routing.model import Shown
from awgbot.agent.subscription.model import Sub
from awgbot.agent.traffic.model import Usage
from awgbot.agent.users.model import Profile
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import homebridge
from awgbot.bot.screens.profile import ProfileView
from awgbot.bot.screens.profile import view as profile_view

_PAUSED: Final = BITS["paused"]


@dataclass(frozen=True)
class Subject(ProfileView):
    """Свой профиль на экранах пользователя: вид профиля и отметка предупреждения о конце срока."""
    warned: bool = False

    @property
    def notified_thresholds(self) -> bool:
        """Прежнее имя отметки «о скором конце уже сказано»; тексту важно только, есть ли она."""
        return self.warned


def subject(profile: Profile, sub: Sub, usage: Usage, warned: bool) -> Subject:
    """Вид из ответов `users.get`, `subscription.get`, `traffic.month`, `subscription.warned`."""
    base = profile_view(profile, sub, usage)
    return Subject(**{f.name: getattr(base, f.name) for f in fields(base)}, warned=bool(warned))


def _reads(agent: Any, pid: int) -> list[Any]:
    return [agent.users.get.call(pid), agent.subscription.get.call(pid), agent.traffic.month.call(pid),
            agent.subscription.warned.call(pid)]


async def read_subject(agent: Any, who: Who) -> Subject | None:
    """Свой профиль одной пачкой; профиля нет — `None`."""
    pid = dv.profile_of(who)
    if pid is None:
        return None
    profile, sub, usage, warned = await agent.batch(*_reads(agent, int(pid)))
    return subject(profile, sub, usage, warned)


def pause_flags(client: Any) -> tuple[bool, bool]:
    """(paused_user, can_pause). «Снять» — только своя пауза (mode=user):
    административную снимает админ. «Пауза» — есть срок и дни на счету."""
    paused_any = client.is_paused or bool(int(client.block_reason) & _PAUSED)
    paused_user = client.is_paused and client.pause_mode == "user"
    can_pause = (not paused_any and bool(client.period_end)
                 and client.status == "active"
                 and int(client.pause_balance_days) > 0)
    return paused_user, can_pause


# ── «💳 Подписка» ────────────────────────────────────────────────────────────

def sub_parts_of(client: Subject, routing_visible: bool) -> tuple[str, Any]:
    paused_user, can_pause = pause_flags(client)
    return (texts.subscription_text(client, routing_visible=routing_visible),
            kb.subscription_kb(client.id, paused_user=paused_user, can_pause=can_pause))


async def sub_screen(agent: Any, who: Who) -> tuple[Subject, tuple[str, Any]] | None:
    """Свой профиль и (текст, клавиатура) «💳 Подписка» — одной пачкой; профиля нет — `None`."""
    pid = dv.profile_of(who)
    if pid is None:
        return None
    profile, sub, usage, warned, shown = await agent.batch(*_reads(agent, int(pid)),
                                                           agent.routing.shown.call(int(pid)))
    client = subject(profile, sub, usage, warned)
    return client, sub_parts_of(client, homebridge.facts(shown, health=False).routing_visible)


async def sub_parts(agent: Any, who: Who) -> tuple[str, Any] | None:
    """(текст, клавиатура) «💳 Подписка»; профиля нет — `None`."""
    found = await sub_screen(agent, who)
    return None if found is None else found[1]


# ── главная ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Home:
    client: Subject
    server_ok: bool
    used: int                             # занято мест
    held: list[dv.DeviceView]             # удерживаемые чужие; у первого — стороны (ссылка на владельца)
    month: dict[str, int]                 # расход профиля за месяц прежними ключами: rx_month, tx_month
    shown: Shown | None = None            # РФ-доступ профиля глазами его экранов


async def home(agent: Any, who: Who) -> Home | None:
    """Всё о главной (см. шапку); профиля нет — `None`."""
    pid = dv.profile_of(who)
    if pid is None:
        return None
    profile, sub, usage, warned, ok, used, held, shown = await agent.batch(
        *_reads(agent, int(pid)), agent.health.server_ok.call(), agent.devices.count.call(int(pid)),
        agent.devices.held.call(int(pid)), agent.routing.shown.call(int(pid)))
    found: list[Device] = list(held)
    views = [dv.view(d) for d in found]
    if found:
        parties = await agent.devices.parties(found[0].id)
        views[0] = dv.view(found[0], None, parties)
    return Home(subject(profile, sub, usage, warned), bool(ok), int(used), views,
                {"rx_month": int(usage.month.rx), "tx_month": int(usage.month.tx)}, shown)


def main_parts_of(found: Home, legacy: homebridge.Legacy) -> tuple[str, Any]:
    """(текст, клавиатура) главной из прочитанного у агента; `legacy` — РФ-доступ прежними именами и
    имя бота."""
    client, used, limit = found.client, found.used, int(found.client.device_limit)
    text = texts.greeting_client(client, found.server_ok, (used, limit), legacy.routing_ok, held=found.held,
                                 traffic=found.month, routing_on=legacy.routing_on, bot_username=legacy.bot_username)
    markup = kb.client_main(has_devices=used > 0 or bool(found.held), routing_visible=legacy.routing_visible,
                            client_id=client.id, can_add=not limit or used < limit)
    return text, markup


async def main_parts(agent: Any, who: Who) -> tuple[str, Any] | None:
    """(текст, клавиатура) главной пользователя; профиля нет — `None`."""
    found = await home(agent, who)
    if found is None:
        return None
    return main_parts_of(found, homebridge.facts(found.shown))


__all__ = ["Home", "Subject", "home", "main_parts", "main_parts_of", "pause_flags", "read_subject", "sub_parts",
           "sub_parts_of", "sub_screen", "subject"]
