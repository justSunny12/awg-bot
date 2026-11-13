"""Вид экрана объявления (bot/screens/broadcast) над подставным агентом: кандидаты, адреса, план.

- кандидаты — владельцы, кроме администратора и служебного; держатель (профиль-держатель) в выбор
  не попадает; порядок — как у прежней выборки `ORDER BY name COLLATE NOCASE`: без учёта регистра
  только латиница, равные имена — по номеру;
- адрес — первая привязка Telegram участника; участник без неё адреса не получает, профиль без
  участника (приглашение не принято) — тоже;
- адреса набора — каждый один раз и без аккаунта администратора; «есть кому ещё» — только
  держатели устройств;
- сроки: на открытой приостановке администратора конец — сохранённый; статус — как у подписки;
- экран — два обхода (перечень, затем одна пачка), а при уже прочитанных кандидатах — один; набор
  больше предела договора делится на части, ответы частей сливаются, план — по имени поверх частей.

Цена ошибки: объявление уходит администратору самому себе или дважды одному человеку; держатель
получает «С продлением» как владелец; порядок кнопок в выборе прыгает от прежнего.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.subscription import model as sm
from awgbot.agent.users import model as um
from awgbot.bot.agent import AgentClient, scope
from awgbot.bot.screens import broadcast as bcv
from awgbot.common import config
from awgbot.proto.types import Page
from tests.fakeagent import MOMENT, FakeAgent, fill
from tests.fakeagent_samples import ADMIN_TG

pytestmark = pytest.mark.unit

END = "2027-01-01T00:00:00+00:00"


def _profile(pid: int, name: str, **kw) -> um.Profile:
    return fill(um.Profile, id=pid, name=name, kind=kw.pop("kind", "owner"), state="active", participant=100 + pid,
                device_limit=3, created_at=MOMENT, **kw)


def _tg(subject: int | str) -> BindingRef:
    return BindingRef(provider="telegram", subject=str(subject), label="", handle="")


def _cli() -> BindingRef:
    return BindingRef(provider="cli", subject="root", label="", handle="")


class Counting:
    """Транспорт, который считает обходы агента."""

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


@pytest.fixture()
def fake():
    agent = FakeAgent("client")
    profiles = (_profile(1, "Admin", admin=True), _profile(2, "boris"), _profile(3, "Anna"), _profile(4, "Яна"),
                _profile(5, "ваня"), _profile(6, "Holder", kind="guest"), _profile(7, "anna"))
    agent.answer("users.list", Page(items=profiles))
    owners = {2: [_tg(9002)], 3: [_cli(), _tg(9003), _tg(9033)], 4: [], 5: [_tg(9005)], 7: [_tg(9007)]}
    agent.answer("users.recipients", lambda profiles, owners_only: [
        um.Recipient(participant=100 + p, owns=[p], holds=False, bindings=owners[p]) for p in profiles if p in owners])
    agent.answer("subscription.get", lambda profile: fill(sm.Sub, profile=profile, kind="year", start=MOMENT, end=END,
                                                          status="expired" if profile == 5 else "active"))
    return agent


@pytest.fixture()
def counting(fake):
    found = Counting(fake)
    found.client = AgentClient.connect(found)          # привет — один на транспорт
    return found


async def _look(counting, *args, **kw) -> bcv.Look:
    with scope(f"telegram:{ADMIN_TG}", None):
        return await bcv.look(counting.client, *args, **kw)


async def test_candidates_are_owners_without_the_admin_in_the_old_nocase_order(counting):
    found = await _look(counting)
    assert [c.name for c in found.targets] == ["Anna", "anna", "boris", "Яна", "ваня"]
    assert counting.trips[-2:] == ["users.list", ("users.recipients",) + ("subscription.get",) * 5]


async def test_the_address_is_the_first_telegram_binding_and_nothing_without_one(counting):
    found = await _look(counting)
    by = {c.name: c.tg_id for c in found.targets}
    assert by == {"Anna": 9003, "anna": 9007, "boris": 9002, "Яна": None, "ваня": 9005}
    assert [c.name for c in found.candidates(extend=True)] == ["Anna", "anna", "boris", "ваня"]
    assert [c.name for c in found.selected([4, 2, 99])] == ["boris"], "без адреса и чужой номер — не отмечены"


async def test_the_term_of_an_open_admin_pause_is_the_saved_end(fake, counting):
    saved = "2026-12-01T00:00:00+00:00"
    pause = sm.Pause(mode="admin_open", since=MOMENT, reserved_days=0, saved_end=saved)
    fake.answer("subscription.get", lambda profile: fill(sm.Sub, profile=profile, kind="year", start=MOMENT,
                                                         end=None if profile == 2 else END, status="active",
                                                         pause=pause if profile == 2 else None))
    found = await _look(counting)
    by = {c.id: c for c in found.targets}
    assert by[2].effective_period_end == saved and by[3].effective_period_end == END


async def test_addresses_of_a_set_are_unique_without_the_admin_and_friends_are_holders_only(fake, counting):
    fake.answer("users.recipients", lambda profiles, owners_only: [
        um.Recipient(participant=1, owns=[2], holds=True, bindings=[_tg(9002)]),
        um.Recipient(participant=2, owns=[], holds=True, bindings=[_tg(config.ADMIN_ID)]),
        um.Recipient(participant=3, owns=[3], holds=False, bindings=[_tg(9003)]),
        um.Recipient(participant=4, owns=[], holds=True, bindings=[_cli()])])
    found = await _look(counting, [2, 3], known=[])
    assert found.tg_ids() == [9002, 9003]
    assert found.friends() is True
    fake.answer("users.recipients", lambda profiles, owners_only: [
        um.Recipient(participant=2, owns=[], holds=True, bindings=[_tg(config.ADMIN_ID)]),
        um.Recipient(participant=3, owns=[3], holds=False, bindings=[_tg(9003)])])
    assert (await _look(counting, [3], known=[])).friends() is False, "администратор-держатель — не «те, с кем делятся»"


async def test_known_candidates_make_the_set_question_one_batch(counting):
    first = await _look(counting)
    counting.trips.clear()
    found = await _look(counting, [2, 3], owners_only=True, days=7, known=first.targets)
    assert counting.trips == [("users.recipients", "subscription.days_plan")]
    assert found.targets == first.targets


async def test_the_plan_names_its_profiles_and_keeps_the_unlimited_without_dates(fake, counting):
    fake.answer("subscription.days_plan", lambda profiles, days: [
        sm.DaysPlan(profile=3, old_end=MOMENT, new_end=END, from_now=False, unlimited=False),
        sm.DaysPlan(profile=2, old_end=None, new_end=None, from_now=False, unlimited=True),
        sm.DaysPlan(profile=5, old_end=MOMENT, new_end=END, from_now=True, unlimited=False)])
    found = await _look(counting, [2, 3, 5], days=7)
    assert [(e.client.name, e.unlimited, e.from_now) for e in found.plan] == [
        ("Anna", False, False), ("boris", True, False), ("ваня", False, True)]
    assert found.plan[0].new_end is not None and found.plan[0].new_end.year == 2027
    assert found.plan[1].old_end is None and found.plan[1].new_end is None


async def test_a_set_over_the_contract_limit_is_asked_in_parts_and_merged(fake, counting):
    many = list(range(1, bcv.SET_MAX + 3))
    asked = []

    def recipients(profiles, owners_only):
        asked.append(len(profiles))
        return [um.Recipient(participant=500, owns=[profiles[0]], holds=False, bindings=[_tg(9500)])]
    fake.answer("users.recipients", recipients)
    found = await _look(counting, many, known=[])
    assert asked == [bcv.SET_MAX, 2]
    assert [(int(r.participant), r.owns) for r in found.recipients] == [(500, [1, bcv.SET_MAX + 1])]
    assert found.tg_ids() == [9500]


async def test_more_reads_than_a_batch_holds_go_in_several_batches(fake, counting):
    from awgbot.proto.frame import MAX_BATCH
    profiles = tuple(_profile(10 + i, f"P{i:03d}") for i in range(MAX_BATCH + 5))
    fake.answer("users.list", Page(items=profiles))
    fake.answer("users.recipients", lambda profiles, owners_only: [])
    found = await _look(counting)
    assert len(found.targets) == MAX_BATCH + 5
    batches = [t for t in counting.trips if isinstance(t, tuple)]
    assert [len(b) for b in batches] == [MAX_BATCH, 6]


async def test_the_list_is_read_to_its_end(fake, counting):
    first = Page(items=(_profile(2, "boris"),), next=2)
    rest = Page(items=(_profile(3, "Anna"),))
    fake.answer("users.list", lambda after, limit: first if after == 0 else rest)
    found = await _look(counting)
    assert [c.name for c in found.targets] == ["Anna", "boris"]
    assert counting.trips[:2] == ["users.list", "users.list"]


def test_the_address_needs_digits():
    assert bcv.address([_tg("abc"), _tg(7)]) is None, "первая привязка Telegram — не номер: адреса нет"
    assert bcv.address([replace(_tg(7), provider="cli")]) is None
