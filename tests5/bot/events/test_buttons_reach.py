"""Кнопка и дверь уведомления доходят до обработчика у роли адресата.

Для каждого события каталога и каждого варианта: действия, которые событие показывает адресату, — ряды кнопок
`actions.markup` по образцу полей события; каждую кнопку (кроме «Скрыть») разбирает маршрут роли этого адресата
(администратор — маршрут администратора, пользователь — пользователя, держатель — гостя). Событие показывает адресату
все действия варианта, кроме перечня `SHOWN`: там агент называет кнопки адресату сам, при выпуске. Кнопка, которую
событие показывает двум адресатам, обязана разбираться у каждого. Двери в словах событий (метки `ref`, `gw_ref`,
ссылки `/start` и `go:` в тексте) — тем же разбором: текст собран `compose.note` по образцу полей каждого шаблона,
и каждая дверь ведёт на экран роли адресата шаблона. Кроме закрытого перечня `PENDING` — кнопок, чьи обработчики ещё
пишутся: он закрыт в обе стороны, строка, чья кнопка уже доходит, — тоже провал.

Цена ошибки: человек нажимает кнопку уведомления — и получает «кнопка устарела», хотя обработчик есть, но у другой
роли; или ссылка из уведомления открывает главную вместо названного в нём экрана.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC
from typing import Final

import pytest
from aiogram import F, Router
from aiogram.types import InlineKeyboardMarkup

from awgbot.bot import links
from awgbot.bot.callbacks import NoteCB
from awgbot.bot.events import actions, compose
from awgbot.bot.events.reads import Extras
from awgbot.bot.filters import RoleFilter
from awgbot.bot.middleware import ADMIN, CLIENT, INVITED
from awgbot.bot.store.msgs import HIDES
from awgbot.proto import events_load
from awgbot.render import events as templates
from awgbot.render.textfmt import rich
from tests5.bot.events._kit import event, sample_fields
from tests5.bot.screens.kit.presses import BUTTON, Chain, chains, handlers, taken

BOT: Final = "guard_bot"
_HREF: Final = re.compile(r'href="https://t\.me/' + BOT + r'\?start=([^"]+)"')
ROUTE: Final = {"admin": ADMIN, "user": CLIENT, "holder": INVITED}       # адресат события → маршрут его чата

# (событие, вариант, действие) → кому из адресатов варианта агент эту кнопку показывает; прочим — нет. Каталог
# называет действия варианта, а не адресата: подписку и продление одной записи агент раздаёт при выпуске — владельцу
# «💳 Подписка», администратору «Продлить», держателям ничего (`agent/subscription/_expiry.py`, `_period.py`,
# `_pause.py`); снятие приостановки с подпиской — только владельцу и только от администратора
_SUB, _EXTEND = "open:subscription", "do:extend"
SHOWN: Mapping[tuple[str, str, str], tuple[str, ...]] = {
    ("evt_subscription_expired", "", _SUB): ("user",),
    ("evt_subscription_expired", "", _EXTEND): ("admin",),
    ("evt_subscription_expires_soon", "plain", _SUB): ("user",),
    ("evt_subscription_expires_soon", "plain", _EXTEND): ("admin",),
    ("evt_subscription_resumed", "by_admin", _SUB): ("user",),
    ("evt_subscription_resumed", "auto", _SUB): (),
    ("evt_subscription_resumed", "email_code", _SUB): (),
    ("evt_subscription_resumed", "by_owner", _SUB): (),
}

# кнопки, чьи обработчики ещё пишутся: «<адресат> <префикс:действие>»
PENDING: Final = frozenset({"admin upd:go", "admin upd:install", "admin upd:retry", "admin upd:mute", "admin upd:menu",
                            "admin nt:gw_retry"})


def _variants(kind: str) -> tuple[str, ...]:
    return events_load.catalog()[kind].variants or ("",)


def shown(kind: str, variant: str) -> dict[str, tuple[str, ...]]:
    """Адресат варианта → действия, которые событие ему показывает."""
    res = events_load.catalog()[kind].resolved(variant)
    return {role: tuple(a for a in res.actions if role in SHOWN.get((kind, variant, a), res.audience))
            for role in res.audience}


def _presses(markup: InlineKeyboardMarkup) -> list[str]:
    return [str(b.callback_data) for row in markup.inline_keyboard for b in row
            if b.callback_data and b.callback_data not in HIDES]


def _name(data: str) -> str:
    return ":".join(data.split(":")[:2])


async def misses(hs: Sequence[Chain]) -> dict[str, set[str]]:
    """«<адресат> <префикс:действие>» кнопок, которых не разбирает маршрут роли адресата → «событие.вариант»."""
    out: dict[str, set[str]] = {}
    for kind in events_load.catalog():
        for variant in _variants(kind):
            fields = sample_fields(kind, variant)
            for role, acts in shown(kind, variant).items():
                for data in _presses(actions.markup(acts, fields)):
                    if not await taken(data, hs, ROUTE[role]):
                        out.setdefault(f"{role} {_name(data)}", set()).add(f"{kind}.{variant}")
    return out


def doors(text: str) -> list[str]:
    """Данные нажатий в тексте: ссылки `/start` своего бота — дверью `go:` без метки «-n», кнопки в тексте — как есть."""
    out = [rich.GO + links.strip_new(p)[0] for p in _HREF.findall(text)]
    return out + [m.group(2) for m in BUTTON.finditer(text) if m.group(2)]


async def text_misses(text: str, role: str, hs: Sequence[Chain]) -> list[str]:
    """Двери текста, которые у адресата `role` не ведут на экран его роли (или которых не разбирает его маршрут)."""
    return [data for data in doors(text) if not await taken(data, hs, ROUTE[role])]


def _text(kind: str, variant: str, role: str) -> str:
    row = event(kind, variant, role, sample_fields(kind, variant), actions=shown(kind, variant)[role])
    note = compose.note(row, tz=UTC, href=compose.screen_href(BOT), extras=Extras())
    assert isinstance(note, compose.Note)
    return note.text


async def door_misses(hs: Sequence[Chain]) -> tuple[dict[str, list[str]], dict[str, int]]:
    """(«событие.вариант адресат» → двери мимо экрана его роли; адресат → сколько дверей увидено)."""
    out: dict[str, list[str]] = {}
    seen: dict[str, int] = {}
    for kind, variant, role in templates.registered():
        text = _text(kind, variant, role)
        seen[role] = seen.get(role, 0) + len(doors(text))
        bad = await text_misses(text, role, hs)
        if bad:
            out[f"{kind}.{variant} {role}"] = bad
    return out, seen


# ── сторож ───────────────────────────────────────────────────────────────────

async def test_every_notice_button_reaches_a_handler_of_its_addressee_but_the_pending() -> None:
    found = await misses(handlers("server"))
    stray = {k: sorted(v) for k, v in found.items() if k not in PENDING}
    assert not stray, f"кнопки уведомлений без обработчика у роли адресата: {stray}"
    assert not PENDING - set(found), f"уже доходят — снять из перечня: {sorted(PENDING - set(found))}"


async def test_every_door_in_the_words_of_an_event_leads_to_a_screen_of_its_addressee() -> None:
    bad, seen = await door_misses(handlers("server"))
    assert not bad, f"двери мимо экрана роли адресата: {bad}"
    # сторож видит двери обеих сторон: иначе пустой итог не доказывал бы ничего
    assert seen.get("admin", 0) > 0 and seen.get("user", 0) > 0, seen


def test_the_shown_list_only_narrows_the_addressees_of_a_real_action() -> None:
    for (kind, variant, action), roles in SHOWN.items():
        res = events_load.catalog()[kind].resolved(variant)
        assert action in res.actions and set(roles) < set(res.audience), (kind, variant, action)


# ── сторож краснеет ──────────────────────────────────────────────────────────

async def _noop(*_: object) -> None:
    return None


def _section(role: str, kind: str) -> list[Chain]:
    """Раздел роли: фильтр роли — на верхнем маршрутизаторе, обработчик кнопки уведомления — во вложенном."""
    top, inner = Router(name=f"{role}.top"), Router(name=f"{role}.inner")
    top.callback_query.filter(RoleFilter(role))
    inner.callback_query.register(_noop, NoteCB.filter(F.kind == kind))
    top.include_router(inner)
    return list(chains(top))


async def test_a_removed_handler_is_found() -> None:
    assert "user nt:sub" in await misses([])


async def test_a_handler_on_the_route_of_another_role_is_found() -> None:
    assert "user nt:sub" in await misses(_section(ADMIN, "sub"))
    assert "user nt:sub" not in await misses(_section(CLIENT, "sub"))


async def test_a_button_shown_to_two_addressees_must_reach_both(monkeypatch: pytest.MonkeyPatch) -> None:
    """Каталог показывает подписку снятия приостановки и владельцу, и держателю: без перечня `SHOWN` маршрут одного
    пользователя держателя не спасает."""
    monkeypatch.setitem(globals(), "SHOWN", {})
    assert {"user", "holder"} <= {r for r, a in shown("evt_subscription_resumed", "by_admin").items() if _SUB in a}
    found = await misses(_section(CLIENT, "sub"))
    assert "holder nt:sub" in found and "user nt:sub" not in found


async def test_a_door_to_a_screen_of_another_role_is_found() -> None:
    hs = handlers("server")
    card = compose.resolve(templates.ref("profile", 7, "P"), compose.screen_href(BOT), Extras())
    device = compose.resolve(templates.ref("device", 7, "D"), compose.screen_href(BOT), Extras())
    assert await text_misses(card, "user", hs) == [rich.GO + "cl-7"]
    assert await text_misses(card, "admin", hs) == []
    assert await text_misses(device, "user", hs) == []
    assert await text_misses(rich.go("cl-7", "P"), "holder", hs) == [rich.GO + "cl-7"]
