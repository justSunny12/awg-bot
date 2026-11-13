"""«🇷🇺 РФ-доступ» и «📋 Свои сайты» на подставном агенте: обработчики роутера маршрутизации, макет
Bot API, хранилище бота во временном каталоге — без базы агента и службы хоста.

- раздел — одна пачка (профиль и раздел доступа), вторая — только при переданных другим или у
  держателя (стороны устройств); все чтения — от нажавшего;
- доступ не виден или профиля нет — всплывашка «временно недоступен» (администратору — где
  разрешить), действий нет;
- отметки ничего не применяют; «✅ Применить» — одно действие агента от `telegram:<номер>` под ключом
  нажатия, с субъектом раздела; отказ со словами — всплывашка этими словами;
- у пользователя номер профиля в кнопке не слушается — раздел свой; у администратора — названный;
- «➕ Сайт»: адреса уходят агенту как ввёл человек, причины отказов — словами по причине договора;
- страницу раздела и «Сайтов» помнит чат смотрящего.

Цена ошибки: экран из нескольких пачек показывает отметки, которых уже нет; применение мимо агента —
без прав и журнала; пользователь, подставивший чужой номер в кнопку, правит чужой раздел.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.access.model import Who
from awgbot.agent.devices.model import Parties, Party
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.routing import model as m
from awgbot.agent.users.model import Profile
from awgbot.bot import paging, texts, ui
from awgbot.bot.agent import AgentClient
from awgbot.bot.callbacks import RoutingCB
from awgbot.bot.handlers import routing as routing_h
from awgbot.bot.states import RoutingDomains
from awgbot.bot.store import Store
from awgbot.bot.texts.refusals import routing as words
from tests.botkit import Chat, dispatcher
from tests.fakeagent import MOMENT, FakeAgent
from tests.fakeagent_samples import ADMIN, ADMIN_TG, DEVICE, PROFILE, USER, USER_TG

pytestmark = pytest.mark.e2e

ACTOR = f"telegram:{USER_TG}"
LAPTOP, LENT, OTHER, HOLDER = 12, 13, 9, 21


class Counting:
    """Транспорт клиента, который считает обходы агента: вызов и пачка — по одному."""

    def __init__(self, inner: FakeAgent) -> None:
        self.inner, self.trips = inner, []

    @property
    def via(self) -> str:
        return self.inner.via

    def call(self, method, params=None, **kw):
        self.trips.append(method)
        return self.inner.call(method, params, **kw)

    def call_batch(self, calls, **kw):
        self.trips.append(tuple(op for op, _p in calls))
        return self.inner.call_batch(calls, **kw)

    def hello(self, **kw):
        return self.inner.hello(**kw)


def _profile(pid: int = PROFILE, name: str = "Vera", *, admin: bool = False, kind: str = "owner") -> Profile:
    return Profile(id=pid, name=name, kind=kind, service=False, admin=admin, state="active", participant=USER,
                   device_limit=3, blocked=[], routing=True, created_at=MOMENT)


def _panel(*switches: m.Switch, lent=(), domains=(), visible: bool = True) -> m.Panel:
    on = sum(1 for s in switches if s.on)
    return m.Panel(visible=visible, devices=list(switches), lent=list(lent), on=on, total=len(switches),
                   domains=list(domains), link_ok=True)


PHONE = m.Switch(device=DEVICE, name="Phone", on=True, keyed=True, owner=PROFILE, held=False)
NOTE = m.Switch(device=LAPTOP, name="Laptop", on=False, keyed=True, owner=PROFILE, held=False)


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    agent.answer("access.whoami", Who(actor=ACTOR, participant=USER, roles=["user"], profile=PROFILE, holder=None,
                                      held=[], name="Vera"))
    agent.answer("users.get", lambda profile: _profile(profile))
    agent.answer("routing.panel", _panel(PHONE, NOTE))
    return agent


def _world(fake, tmp_path, uid: int = USER_TG):
    counting = Counting(fake)
    router = routing_h.router
    router._parent_router = None                     # роутер модульный: отцепить от диспетчера соседнего теста
    dp = dispatcher(AgentClient.connect(counting), router, role="client", store=Store(str(tmp_path / "ui.db")))
    return Chat(dp, uid), counting


@pytest.fixture()
def world(fake, tmp_path):
    return _world(fake, tmp_path)


def _labels(chat: Chat) -> list[str]:
    markup = [c.markup for c in chat.calls if c.markup is not None][-1]
    return [b.text for row in markup.inline_keyboard for b in row]


def _bodies(chat: Chat) -> list[str]:
    return [c.body or "" for c in chat.calls if c.head.startswith(("+ send", "= edit"))]


def _toasts(chat: Chat) -> list[str]:
    return [c.toast for c in chat.calls if c.toast]


def _reads(fake: FakeAgent) -> list[tuple[str, str | None]]:
    return [(s.op, s.actor) for s in fake.calls if s.op != "access.whoami"]


# ── раздел ───────────────────────────────────────────────────────────────────

async def test_the_section_is_one_batch_read_from_the_presser(world, fake):
    chat, counting = world
    await chat.press(RoutingCB(action="panel", ref=PROFILE).pack())
    trips = [t for t in counting.trips if t != "access.whoami"]
    assert trips == [("users.get", "routing.panel")], trips
    assert {a for _op, a in _reads(fake)} == {ACTOR}
    assert any(label.startswith("✅ Phone") for label in _labels(chat)), _labels(chat)
    assert any(label.startswith("☑️ Laptop") for label in _labels(chat)), _labels(chat)


async def test_a_user_reads_his_own_section_whatever_number_the_button_names(world, fake):
    chat, _counting = world
    await chat.press(RoutingCB(action="panel", ref=OTHER).pack())
    assert [s.args.get("profile") for s in fake.calls if s.op == "routing.panel"] == [PROFILE]


async def test_lent_and_held_devices_are_named_by_a_second_batch(fake, tmp_path):
    fake.answer("access.whoami", Who(actor=ACTOR, participant=USER, roles=["holder"], profile=None, holder=HOLDER,
                                     held=[LENT], name="Vera"))
    fake.answer("users.get", lambda profile: _profile(profile, kind="guest"))
    held = m.Switch(device=LENT, name="Gift", on=True, keyed=True, owner=OTHER, held=True)
    fake.answer("routing.panel", _panel(held))
    owner = Party(profile=OTHER, name="Donor", bindings=[BindingRef(provider="telegram", subject="7777",
                                                                    label="Donor", handle="")])
    fake.answer("devices.parties", lambda device: Parties(device=device, owner=owner, holder=None))
    chat, counting = _world(fake, tmp_path)
    await chat.press(RoutingCB(action="panel", ref=0).pack())
    trips = [t for t in counting.trips if t != "access.whoami"]
    assert trips == [("users.get", "routing.panel"), ("devices.parties",)], trips
    assert [s.args.get("profile") for s in fake.calls if s.op == "routing.panel"] == [HOLDER]
    assert "Donor" in _bodies(chat)[-1], _bodies(chat)[-1]


async def test_an_invisible_section_is_refused_without_a_screen(world, fake):
    chat, _counting = world
    fake.answer("routing.panel", _panel(PHONE, visible=False))
    await chat.press(RoutingCB(action="panel", ref=PROFILE).pack())
    assert _toasts(chat) == [texts.ROUTING_UNAVAILABLE]
    assert not _bodies(chat)


async def test_the_admin_hears_where_to_allow(fake, tmp_path):
    fake.answer("access.whoami", Who(actor=f"telegram:{ADMIN_TG}", participant=ADMIN, roles=["admin", "user"],
                                     profile=1, holder=None, held=[], name="Admin"))
    fake.answer("routing.panel", _panel(PHONE, visible=False))
    chat, _counting = _world(fake, tmp_path, ADMIN_TG)
    await chat.press(RoutingCB(action="panel", ref=PROFILE).pack())
    assert _toasts(chat) == [texts.ROUTING_NOT_ALLOWED_ADMIN]
    assert [s.args.get("profile") for s in fake.calls if s.op == "routing.panel"] == [PROFILE]


async def test_a_missing_profile_is_the_same_refusal(world, fake):
    chat, _counting = world
    fake.refuse("users.get", "failed", {"why": "no_profile"})
    await chat.press(RoutingCB(action="panel", ref=PROFILE).pack())
    assert _toasts(chat) == [texts.ROUTING_UNAVAILABLE]


# ── отметки и применение ─────────────────────────────────────────────────────

async def test_marks_apply_nothing_and_apply_is_one_act_under_the_press_key(world, fake):
    chat, _counting = world
    await chat.press(RoutingCB(action="dev", ref=DEVICE).pack())
    assert not fake.acts, "отметка применила"
    assert "✅ Применить" in _labels(chat)
    await chat.press(RoutingCB(action="apply", ref=PROFILE).pack())
    assert [(d.op, d.actor, d.outcome) for d in fake.acts] == [("routing.subject_put", ACTOR, "ok")]
    done = fake.acts[0]
    assert done.idem and done.args["profile"] == PROFILE
    assert done.args["changes"] == [m.DeviceSwitch(device=DEVICE, on=False)]
    assert _toasts(chat)[-1] == texts.routing_devices_toast({"Phone": False})


async def test_apply_without_marks_is_stale_and_acts_nothing(world, fake):
    chat, _counting = world
    await chat.press(RoutingCB(action="apply", ref=PROFILE).pack())
    assert not fake.acts
    assert _toasts(chat) == [ui.Toast.stale]


async def test_a_refused_apply_speaks_its_words(world, fake):
    chat, _counting = world
    fake.refuse("routing.subject_put", "failed", {"why": "not_allowed", "device": DEVICE})
    await chat.press(RoutingCB(action="all", ref=PROFILE).pack())
    await chat.press(RoutingCB(action="apply", ref=PROFILE).pack())
    assert _toasts(chat)[-1] == words.WORDS[("routing.subject_put", "not_allowed")]


async def test_a_held_device_of_another_subject_is_not_marked_by_the_owner(world, fake):
    chat, _counting = world
    lent = fake.samples["devices.get"]
    fake.answer("devices.get", lambda device: replace(lent, id=device, holder=HOLDER))
    await chat.press(RoutingCB(action="dev", ref=LENT).pack())
    assert _toasts(chat) == [texts.ROUTING_UNAVAILABLE]
    assert not any(s.op == "routing.panel" for s in fake.calls)


# ── свои сайты ───────────────────────────────────────────────────────────────

async def test_added_sites_go_as_typed_and_refusals_are_worded_by_reason(world, fake):
    chat, _counting = world
    fake.answer("routing.domains_add", lambda profile, entries: m.DomainsAdded(
        added=["ozon.ru"], refused=[m.DomainRefused(entry="x", why="format"), m.DomainRefused(entry="a..ru",
                                                                                             why="chars")],
        over_limit=0, limit=100, routed_now=0, routed_later=1))
    await chat.press(RoutingCB(action="add", ref=PROFILE, tag="panel").pack())
    state = chat.dp.fsm.get_context(chat.bot, chat.uid, chat.uid)
    assert await state.get_state() == RoutingDomains.value
    await chat.say("ozon.ru x\na..ru")
    added = [d for d in fake.acts if d.op == "routing.domains_add"]
    assert [(d.actor, d.args["profile"], d.args["entries"]) for d in added] == [(ACTOR, PROFILE, ["ozon.ru x\na..ru"])]
    report = "\n".join(_bodies(chat))
    assert words.REASONS["chars"] in report and words.REASONS["format"].split(" вида ")[0] in report, report


async def test_the_sites_screen_is_one_batch_and_delete_rereads_before_removing(world, fake):
    from awgbot.bot import keyboards as kb
    chat, counting = world
    fake.answer("routing.domains", ["a.ru", "b.ru"])
    await chat.press(RoutingCB(action="sites", ref=PROFILE).pack())
    assert [t for t in counting.trips if t != "access.whoami"] == [("routing.shown", "routing.domains")]
    await chat.press(RoutingCB(action="del", ref=PROFILE, idx=0, tag=kb.entry_tag("b.ru")).pack())
    assert not fake.acts, "удалён адрес не по метке"
    await chat.press(RoutingCB(action="del", ref=PROFILE, idx=1, tag=kb.entry_tag("b.ru")).pack())
    assert [(d.op, d.args["domain"]) for d in fake.acts] == [("routing.domain_remove", "b.ru")]


async def test_clear_is_one_act_of_the_subject(world, fake):
    chat, _counting = world
    fake.answer("routing.domains_clear", 2)
    await chat.press(RoutingCB(action="clear_yes", ref=OTHER).pack())
    assert [(d.op, d.args["profile"]) for d in fake.acts] == [("routing.domains_clear", PROFILE)]


# ── страница — по чату смотрящего ────────────────────────────────────────────

async def test_the_page_is_remembered_by_the_viewers_chat(fake, tmp_path, monkeypatch):
    seen: list[tuple[int, str, int]] = []
    real = paging.page_of
    monkeypatch.setattr(paging, "page_of", lambda chat, screen, ref=0: seen.append((chat, screen, ref)) or
                        real(chat, screen, ref))
    fake.answer("access.whoami", Who(actor="telegram:4343", participant=ADMIN, roles=["admin", "user"], profile=1,
                                     holder=None, held=[], name="Admin"))
    chat, _counting = _world(fake, tmp_path, 4343)
    await chat.press(RoutingCB(action="panel", ref=PROFILE).pack())
    await chat.press(RoutingCB(action="sites", ref=PROFILE).pack())
    assert (4343, "rtpanel", PROFILE) in seen and (4343, "rtsites", PROFILE) in seen, seen
