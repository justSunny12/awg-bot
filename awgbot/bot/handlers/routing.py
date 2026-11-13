"""
handlers/routing.py — роутер условной маршрутизации: раздел профиля.

Один экран «🇷🇺 РФ-доступ»: отметки устройств (свои и удерживаемые), «Все
устройства», свои сайты — счётчиком и отдельным экраном «📋 Свои сайты». Для
пользователя и гостя — над СВОИМ профилем, для админа — над любым: своим (вход с
главной) или чужим (из карточки профиля). Админское разрешение — в settings/sections.py.

Нажатия раздела и ввод «➕ Сайт» идут над клиентом агента — handlers/rfaccess.py; он
регистрируется на этом роутере ниже команд, которые ввод сбрасывают. Здесь — роутер, эти
команды (вход по коду живёт у пользователя) и прежняя сборка раздела для реестра экранов вне
события (обработчик позван напрямую, не диспетчером).

Ключевое свойство фичи: конфиг устройства от переключения НЕ меняется —
тумблер не влечёт ни перевыпуска ссылок, ни предупреждений.
"""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from awgbot.common import config
from awgbot.bot import keyboards as kb
from awgbot.bot import ui
from awgbot.bot import texts
from awgbot.bot.callbacks import ClientCB, FriendCB, Menu
from awgbot.bot.filters import RoleFilter
from awgbot.bot.handlers import pick
from awgbot.bot.handlers.common import call
from awgbot.bot.states import RoutingDomains

router = Router(name="routing")
# Админ тоже пользуется VPN (middleware отдаёт ему role=admin и client=None);
# гость (invited) — субъект своих переданных устройств и своего списка.
router.message.filter(RoleFilter("client", "admin", "invited"))
router.callback_query.filter(RoleFilter("client", "admin", "invited"))


async def _profile(services, client, ref: int = 0):
    """Профиль, над которым действие. Пользователь — только свой; админ (client=None)
    — тот, чей id в кнопке, без id — собственный. None — профиля нет."""
    if client is not None:
        return client
    if ref:
        return await call(services.db.get_client, ref)
    return await call(services.db.get_client_by_tg, config.ADMIN_ID)


def _back_target(client, speaker) -> str:
    """Куда ведёт «Назад» из раздела: пользователь и админ в своём — на главную,
    гость — на свою главную, админ в чужом — в карточку того профиля."""
    if speaker is None and client.tg_id != config.ADMIN_ID:
        return ClientCB(action="open", client_id=client.id).pack()
    if getattr(client, "is_guest", False):
        return FriendCB(action="refresh").pack()
    return Menu(action="main").pack()


def _back_label(back_target: str) -> str:
    """Выход на главную (свою или гостя) — «⬅️ В меню», в карточку профиля — «⬅️ Назад»."""
    home = (Menu(action="main").pack(), FriendCB(action="refresh").pack())
    return ui.MENU_LABEL if back_target in home else ui.BACK_LABEL


def _foreign(client, speaker) -> bool:
    """Админ открыл чужой раздел: имя профиля — в заголовок, переподключается владелец."""
    return speaker is None and client.tg_id != config.ADMIN_ID


def _scope(client) -> str:
    return f"rf:{client.id}"


def _saved(devices) -> dict:
    """Сохранённое состояние отметок — по устройствам экрана."""
    return {d.id: bool(d.routing_on) for d in devices}


async def _donors(services, client) -> str:
    """У гостя — «от профиля X» в заголовок (хвост с кнопок ушёл сюда)."""
    if not getattr(client, "is_guest", False):
        return ""
    from awgbot.render.textfmt import client_link
    names: dict = {}
    for d in await call(services.routing_devices, client.id):
        if d.is_lent:
            owner = await call(services.db.get_client, d.client_id)
            if owner is not None:
                names[owner.id] = client_link(owner)
    return ("от профиля " + ", ".join(names.values())) if names else ""


async def panel_view(services, client, back_target: str, viewer_chat: int | None = None,
                     *, state=None, profile: str = ""):
    """(text, markup) раздела РФ-доступа. state — FSM смотрящего: отметки
    экрана из него (без state — сохранённые, ряда «Применить» нет)."""
    devices = await call(services.routing_devices, client.id)
    enabled, total = await call(services.routing_device_counts, client.id)
    lent_out = await call(services.routing_lent_out, client.id)
    domains = await call(services.routing_domains, client.id)
    link_ok = await call(services.routing_link_ok)
    saved = _saved(devices)
    marks = await pick.load(state, _scope(client), saved) if state is not None else dict(saved)
    from awgbot.bot import paging
    # чужой раздел — «· профиль Имя» ссылкой на его карточку; свой у админа — «Мой РФ-доступ»
    from awgbot.util.textfmt import profile_link
    tag = profile_link(client, getattr(services, "bot_username", "") or "") if profile else ""
    own_admin = not profile and client.tg_id == config.ADMIN_ID
    text = texts.routing_panel_text(enabled=enabled, total=total, domains=domains,
                                    lent_out=lent_out, link_ok=link_ok, profile=tag,
                                    donors=await _donors(services, client), own_admin=own_admin)
    return text, kb.routing_panel(
        client.id, devices, marks=marks, dirty=bool(pick.changed(marks, saved)),
        n_domains=len(domains), back_target=back_target, back_label=_back_label(back_target),
        page=paging.page_of(viewer_chat or client.tg_id, "rtpanel", client.id))


async def sites_view(services, client, viewer_chat: int | None = None):
    """viewer_chat — чат смотрящего: страницу помнит он, а не профиль (админ
    листает чужой список из своего чата)."""
    domains = await call(services.routing_domains, client.id)
    from awgbot.bot import paging
    return (texts.routing_sites_text(domains),
            kb.routing_sites(client.id, domains,
                             page=paging.page_of(viewer_chat or client.tg_id, "rtsites", client.id)))


async def screen_for(services, client, ref: int, kind: str, state=None):
    """Экран реестра: kind = rf | sites; client — говорящий (None у админа),
    ref — профиль; state — FSM смотрящего (возврат из вложенного экрана —
    с неприменёнными отметками). None — профиля нет или фича ему не выдана."""
    profile = await _profile(services, client, ref)
    if profile is None or not await call(services.routing_client_visible, profile):
        return None
    viewer = client.tg_id if client is not None else config.ADMIN_ID   # страницу помнит смотрящий
    if kind == "sites":
        return await sites_view(services, profile, viewer)
    return await panel_view(services, profile, _back_target(profile, client), viewer, state=state,
                            profile=profile.name if _foreign(profile, client) else "")


# Команды во время ввода «➕ Сайт»: роутер маршрутизации стоит раньше роутера пользователя,
# и /start или /code ушли бы в список сайтов. Сброс ввода и обычная обработка —
# как у гостя, чей роутер стоит раньше этого.
@router.message(RoutingDomains.value, CommandStart(deep_link=True), RoleFilter("client"))
async def routing_input_start_payload(message: Message, command: CommandObject, client, services, agent, store,
                                      state: FSMContext):
    from awgbot.bot.handlers import client as ch
    await ch.start_client_with_code(message, command, client, services, agent, store, state)


@router.message(RoutingDomains.value, CommandStart(), RoleFilter("client"))
async def routing_input_start(message: Message, agent, who, store, state: FSMContext):
    from awgbot.bot.handlers import client as ch
    await ch.start_client(message, agent, who, store, state)


@router.message(RoutingDomains.value, Command("code"), RoleFilter("client"))
async def routing_input_code(message: Message, command: CommandObject, agent, store, state: FSMContext):
    from awgbot.bot.handlers import client as ch
    await ch.code_client(message, command, agent, store, state)


# Нажатия раздела и ввод «➕ Сайт» — над агентом (handlers/rfaccess, на этом роутере). Ввод
# регистрируется после команд выше — порядок проверки прежний, кто бы из двух модулей ни был
# загружен первым: этот модуль целиком исполняется раньше обработчиков того.
from awgbot.bot.handlers import rfaccess as _rf  # noqa: E402,F401

__all__ = ["router", "panel_view", "sites_view", "screen_for"]
