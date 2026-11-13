"""rfaccess.py — «🇷🇺 РФ-доступ» профиля и «📋 Свои сайты», «👥 Кому доступен», «⚙️ Параметры» и
уведомление о замере шлюза при включении у администратора: чтения у агента, сборка — здесь.

Тексты и клавиатуры читают прежние имена полей: переключатель — `id`, `name`, `routing_on`,
`is_managed`; переданное другому — имя и держатель (`holder_name`, `holder_tg_name`,
`holder_tg_username`, `holder_tg_id`); профиль в «Кому доступен» — `id`, `name`, `routing_allowed`.
Виды ниже собираются из ответов агента и отдают те же значения под теми же именами — текст
печатает прежние байты.

Обходы агента. Раздел — одна пачка (профиль и раздел доступа одним чтением); есть переданные
другим или профиль — держатель чужих — вторая: стороны этих устройств (имена держателей в тексте,
владельцы — в заголовке у держателя), их номеров до первой пачки не знать. «Свои сайты» и
проверка «виден ли доступ» перед действием — одна пачка.

Права — у агента: чужой профиль он не отдаёт (`denied{owner}`), несуществующего нет
(`failed{no_profile}`); для экрана оба — «профиля нет», а доступ невидим — та же всплывашка,
что прежде.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Parties
from awgbot.agent.routing.model import AdminLine, Panel, Params, Probe, Shown
from awgbot.agent.users.model import NO_PROFILE, Profile
from awgbot.bot import keyboards as kb
from awgbot.bot import paging, texts, ui
from awgbot.bot.callbacks import ClientCB, FriendCB, Menu
from awgbot.bot.handlers import pick
from awgbot.bot.screens import devices as dv
from awgbot.bot.screens import slots as sc
from awgbot.bot.texts.fmt import profile_link
from awgbot.proto.errors import ApiError
from awgbot.proto.frame import MAX_BATCH
from awgbot.render.textfmt import client_link

_HOME: Final = (Menu(action="main").pack(), FriendCB(action="refresh").pack())


# ── кто смотрит и чей раздел ─────────────────────────────────────────────────

def is_admin(who: Who) -> bool:
    return "admin" in who.roles


def role_of(who: Who) -> str:
    """Роль экранов реестра: администратор, гость (только профиль-держатель), пользователь."""
    if is_admin(who):
        return "admin"
    return "invited" if who.profile is None and who.holder is not None else "client"


def subject_of(who: Who, ref: int = 0) -> int | None:
    """Профиль, над которым действие: у пользователя и гостя — только свой (номер в кнопке не
    слушается); у администратора — названный кнопкой, без номера — свой."""
    if is_admin(who):
        return int(ref) if ref else who.profile
    return dv.profile_of(who)


def scope(profile: int) -> str:
    """Область отметок раздела в данных диалога (handlers/pick)."""
    return f"rf:{profile}"


def gone(error: ApiError) -> bool:
    """Отказ, после которого профиля для этого человека нет: чужой или не существует."""
    return error.name == "denied" or (error.name == "failed" and error.data.get("why") == NO_PROFILE)


# ── виды с прежними именами полей ────────────────────────────────────────────

@dataclass(frozen=True)
class SwitchView:
    """Переключатель устройства на экране (свои непереданные, затем удерживаемые)."""
    id: int
    name: str
    routing_on: int
    is_managed: bool
    client_id: int                        # владелец
    holder_client_id: int | None          # у удерживаемого — субъект раздела

    @property
    def is_lent(self) -> bool:
        return self.holder_client_id is not None


@dataclass(frozen=True)
class LentView:
    """Своё устройство, переданное другому: строка «у профиля …» ссылкой на держателя."""
    id: int
    name: str
    holder_name: str = ""
    holder_tg_name: str = ""
    holder_tg_username: str = ""
    holder_tg_id: int | None = None


@dataclass(frozen=True)
class OwnerView:
    """Владелец удерживаемого устройства — ссылкой в заголовке раздела держателя."""
    id: int
    name: str
    tg_name: str = ""
    tg_username: str = ""
    tg_id: int | None = None


@dataclass(frozen=True)
class GrantView:
    """Профиль в «👥 Кому доступен»."""
    id: int
    name: str
    routing_allowed: int


@dataclass(frozen=True)
class Section:
    """Раздел профиля: профиль, ответ раздела доступа и виды для текста и кнопок."""
    profile: Profile
    panel: Panel
    devices: list[SwitchView]
    lent: list[LentView] = field(default_factory=list)
    donors: list[OwnerView] = field(default_factory=list)

    @property
    def visible(self) -> bool:
        return self.panel.visible

    def saved(self) -> dict[int, bool]:
        """Сохранённое состояние отметок — по устройствам экрана."""
        return {d.id: bool(d.routing_on) for d in self.devices}


def _chunks(calls: list[Any]) -> list[list[Any]]:
    return [calls[i:i + MAX_BATCH] for i in range(0, len(calls), MAX_BATCH)]


async def section(agent: Any, profile: int | None) -> Section | None:
    """Раздел профиля (см. «Обходы агента» в шапке); профиля нет, он чужой или не назван — `None`."""
    if not profile:
        return None
    try:
        prof, panel = await agent.batch(agent.users.get.call(profile), agent.routing.panel.call(profile))
    except ApiError as e:
        if gone(e):
            return None
        raise
    devices = [SwitchView(id=int(s.device), name=s.name, routing_on=int(s.on), is_managed=bool(s.keyed),
                          client_id=int(s.owner), holder_client_id=int(profile) if s.held else None)
               for s in panel.devices]
    guest = prof.kind == "guest"
    held = [s.id for s in devices if s.is_lent] if guest else []
    named = [int(x.device) for x in panel.lent] + held
    sides: dict[int, Parties] = {}
    for chunk in _chunks([agent.devices.parties.call(d) for d in named]):
        sides.update({int(p.device): p for p in await agent.batch(*chunk)})
    lent: list[LentView] = []
    for x in panel.lent:
        party = sides.get(int(x.device))
        name, label, handle, account = dv._person(party.holder if party is not None else None)
        lent.append(LentView(id=int(x.device), name=x.name, holder_name=name, holder_tg_name=label,
                             holder_tg_username=handle, holder_tg_id=account))
    donors: dict[int, OwnerView] = {}
    for d in held:
        party = sides.get(d)
        if party is None or int(party.owner.profile) in donors:
            continue
        name, label, handle, account = dv._person(party.owner)
        donors[int(party.owner.profile)] = OwnerView(id=int(party.owner.profile), name=name, tg_name=label,
                                                     tg_username=handle, tg_id=account)
    return Section(profile=prof, panel=panel, devices=devices, lent=lent, donors=list(donors.values()))


async def visible(agent: Any, profile: int | None) -> tuple[Profile, Shown] | None:
    """Профиль и что о доступе видит его экран — перед действием; профиля нет — `None`."""
    if not profile:
        return None
    try:
        prof, shown = await agent.batch(agent.users.get.call(profile), agent.routing.shown.call(profile))
    except ApiError as e:
        if gone(e):
            return None
        raise
    return prof, shown


# ── раздел ───────────────────────────────────────────────────────────────────

def foreign(who: Who, profile: Profile) -> bool:
    """Администратор открыл чужой раздел: имя профиля — в заголовок, переподключается владелец."""
    return is_admin(who) and not profile.admin


def back_target(who: Who, profile: Profile) -> str:
    """Куда ведёт «Назад» из раздела: пользователь и администратор в своём — на главную, гость —
    на свою главную, администратор в чужом — в карточку того профиля."""
    if foreign(who, profile):
        return ClientCB(action="open", client_id=int(profile.id)).pack()
    if profile.kind == "guest":
        return FriendCB(action="refresh").pack()
    return Menu(action="main").pack()


def _back_label(target: str) -> str:
    """Выход на главную (свою или гостя) — «⬅️ В меню», в карточку профиля — «⬅️ Назад»."""
    return ui.MENU_LABEL if target in _HOME else ui.BACK_LABEL


def _donors_line(sec: Section) -> str:
    """У гостя — «от профиля X» в заголовок (хвост с кнопок ушёл сюда)."""
    if sec.profile.kind != "guest" or not sec.donors:
        return ""
    return "от профиля " + ", ".join(client_link(o) for o in sec.donors)


def section_parts(sec: Section, who: Who, chat_id: int, marks: dict[int, bool] | None,
                  bot_username: str = "") -> tuple[str, Any]:
    """(текст, клавиатура) раздела; `marks` — отметки экрана (`None` — сохранённые, ряда
    «Применить» нет); страницу помнит чат смотрящего."""
    saved = sec.saved()
    shown = dict(saved) if marks is None else marks
    alien = foreign(who, sec.profile)
    target = back_target(who, sec.profile)
    panel = sec.panel
    text = texts.routing_panel_text(enabled=int(panel.on), total=int(panel.total), domains=list(panel.domains),
                                    lent_out=sec.lent, link_ok=bool(panel.link_ok),
                                    profile=profile_link(sec.profile, bot_username) if alien else "",
                                    donors=_donors_line(sec), own_admin=not alien and bool(sec.profile.admin))
    pid = int(sec.profile.id)
    return text, kb.routing_panel(pid, sec.devices, marks=shown, dirty=bool(pick.changed(shown, saved)),
                                  n_domains=len(panel.domains), back_target=target, back_label=_back_label(target),
                                  page=paging.page_of(chat_id, "rtpanel", pid))


def sites_parts(profile: int, domains: list[str], chat_id: int) -> tuple[str, Any]:
    """(текст, клавиатура) «📋 Свои сайты»; страницу помнит чат смотрящего (администратор листает
    чужой список из своего чата)."""
    return (texts.routing_sites_text(domains),
            kb.routing_sites(profile, domains, page=paging.page_of(chat_id, "rtsites", profile)))


async def sites(agent: Any, profile: int | None) -> tuple[Shown, list[str]] | None:
    """Виден ли доступ и личный список — одной пачкой; профиля нет — `None`."""
    if not profile:
        return None
    try:
        shown, domains = await agent.batch(agent.routing.shown.call(profile), agent.routing.domains.call(profile))
    except ApiError as e:
        if gone(e):
            return None
        raise
    return shown, list(domains)


async def screen(agent: Any, who: Who, ref: int, kind: str, chat_id: int, state: Any = None,
                 bot_username: str = "") -> tuple[str, Any] | None:
    """Экран реестра: `kind` — rf | sites; `ref` — профиль (у пользователя и гостя — свой);
    `state` — диалог смотрящего: возврат из вложенного экрана — с неприменёнными отметками (без
    него — сохранённые). Профиля нет или доступ ему не виден — `None`."""
    pid = subject_of(who, ref)
    if kind == "sites":
        got = await sites(agent, pid)
        if got is None or not got[0].visible or pid is None:
            return None
        return sites_parts(pid, got[1], chat_id)
    sec = await section(agent, pid)
    if sec is None or not sec.visible:
        return None
    marks = await pick.load(state, scope(int(sec.profile.id)), sec.saved()) if state is not None else None
    return section_parts(sec, who, chat_id, marks, bot_username)


# ── администратор: «👥 Кому доступен» и «⚙️ Параметры» ───────────────────────

async def grantable(agent: Any) -> list[GrantView]:
    return [GrantView(id=int(g.profile), name=g.name, routing_allowed=int(g.allowed))
            for g in await agent.routing.grantable()]


def users_parts(clients: list[GrantView], marks: dict[int, bool] | None, chat_id: int) -> tuple[str, Any]:
    """(текст, клавиатура) «👥 Кому доступен» с отметками `marks` (`None` — сохранённое, ряда
    «Применить» нет); страницу помнит чат смотрящего — второй аккаунт администратора листает свою."""
    saved = {c.id: bool(c.routing_allowed) for c in clients}
    shown = marks if marks is not None else saved
    return texts.routing_users_text(), kb.settings_routing_users(
        clients, shown, dirty=bool(pick.changed(shown, saved)), page=paging.page_of(chat_id, "rtusers"))


def params_dicts(p: Params) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ответ «⚙️ Параметры» прежними словарями: проверка живости и списки."""
    info = {"probe_seconds": p.probe_seconds, "window": p.window, "need": p.need, "availability": p.availability,
            "window_minutes": p.window_minutes, "standby_minutes": p.standby_minutes, "failover": p.failover,
            "interval_minutes": p.interval_minutes}
    lists = {"count": p.lists_count, "updated_at": p.lists_updated_at, "age_seconds": p.lists_age_seconds,
             "every_hours": p.lists_every_hours, "sources": p.lists_sources}
    return info, lists


def admin_info(line: AdminLine | None) -> dict[str, Any] | None:
    """Сводка слотов главной администратора (`routing.admin_shown().line`) прежним словарём строки
    шапки (`texts.routing_admin_status_line`); строки нет — `None`."""
    if line is None:
        return None
    return {"ok": line.ok, "active": line.active, "active_slot": int(line.active_slot),
            "active_virtual": line.active_virtual,
            "standby": [{"name": s.name, "slot": int(s.slot), "state": s.state} for s in line.standby]}


async def params_parts(agent: Any) -> tuple[str, Any]:
    info, lists = params_dicts(await agent.routing.params())
    return texts.routing_params_text(info, lists), kb.routing_params_kb(info, lists["every_hours"])


def probe_warning(got: Probe | None, bot_username: str) -> str:
    """Уведомление при включении доступа по замеру шлюза (`routing.probe`): трафик проходит или
    замерять нечего — пусто. Шлюз назван ссылкой на свою карточку (у шлюзов второго сервера карточки
    нет — именем), имени не узнать — «шлюз РФ-доступа»."""
    if got is None:
        return ""
    if not got.name:
        name = ""
    elif got.virtual or not got.slot:
        name = sc.card_link("", 0, got.name)
    else:
        name = sc.card_link(bot_username, int(got.slot), got.name)
    return texts.routing_gateway_warning(got.verdict, at_start=False, gw=name)


__all__ = ["GrantView", "LentView", "OwnerView", "Section", "SwitchView", "admin_info", "back_target", "foreign",
           "gone", "grantable", "is_admin", "params_dicts", "params_parts", "probe_warning", "role_of", "scope",
           "screen", "section", "section_parts", "sites", "sites_parts", "subject_of", "users_parts", "visible"]
