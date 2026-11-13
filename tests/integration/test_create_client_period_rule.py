"""
Первый период нового профиля — прежнее правило после перевода на модуль
подписок (`subscription.start` в транзакции создания профиля).

Что стережём: начало периода — момент создания, конец — начало плюс вид
периода по календарю (у бессрочного конца нет), вид записан, предел трафика
записан; ответ называет тот же конец, что лёг в базу; период заводится сразу,
до предъявления приглашения; неизвестный вид — отказ до всякой записи;
отказ посередине создания не оставляет профиля без периода или без счёта.

Цена ошибки: профиль без конца периода — бесплатный бессрочный доступ;
конец на экране создания не тот, что в базе, — администратор называет
человеку неверную дату; профиль, оставшийся после отказа, — мусорная запись
с живым приглашением.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.domain.services.types import ServiceError
from awgbot.util import timeutil

pytestmark = pytest.mark.integration


def _counts(services) -> tuple[int, int, int]:
    with services.db._tx() as c:
        return tuple(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                     for t in ("clients", "client_subscription", "client_pause"))


@pytest.mark.parametrize("kind", ["day", "week", "month", "year"])
def test_the_first_period_starts_now_and_ends_one_kind_later(services, kind):
    before = timeutil.now().replace(microsecond=0)
    created = services.create_client("P", 3, kind)
    after = timeutil.now()
    c = services.db.get_client(created.client_id)
    start = timeutil.parse_iso(c.period_start)
    assert before <= start <= after, (c.period_start, before, after)
    assert c.period_end == timeutil.to_iso(timeutil.add_period(start, kind)), \
        "конец первого периода — не начало плюс вид периода"
    assert c.period_kind == kind
    assert abs(created.period_end - timeutil.parse_iso(c.period_end)) < datetime.timedelta(seconds=1), \
        "ответ создания называет не тот конец, что записан"


def test_a_never_period_has_no_end(services):
    created = services.create_client("N", 3, "never")
    c = services.db.get_client(created.client_id)
    assert c.period_kind == "never" and c.period_end is None and created.period_end is None
    assert c.period_start, "у бессрочного не записано начало"


def test_the_period_is_set_before_the_invite_is_claimed(services):
    """Приглашение ещё не предъявлено — профиль уже со сроком: экран профиля
    у администратора показывает дату конца сразу после создания."""
    created = services.create_client("Pending", 3, "month")
    c = services.db.get_client(created.client_id)
    assert c.activation_status == "pending" and c.period_end and c.status == "active"


def test_the_traffic_limit_is_written_with_the_profile(services):
    a = services.create_client("L", 3, "month", traffic_limit=5 * 2 ** 30)
    b = services.create_client("U", 3, "month")
    assert services.db.get_client(a.client_id).traffic_limit == 5 * 2 ** 30
    assert services.db.get_client(b.client_id).traffic_limit == 0


def test_an_unknown_kind_is_refused_before_anything_is_written(services):
    before = _counts(services)
    with pytest.raises(ServiceError):
        services.create_client("K", 3, "fortnight")
    assert _counts(services) == before, "отказ вида периода оставил запись"


def test_a_failure_inside_creation_leaves_no_profile(services, monkeypatch):
    """Запись предела трафика упала внутри создания — ни профиля, ни периода."""
    before = _counts(services)

    def boom(*a, **k):
        raise RuntimeError("DUMMY write failure")
    monkeypatch.setattr(services.agent.traffic._store, "quota_limit_put", boom)   # предел пишет модуль трафика
    with pytest.raises(RuntimeError):
        services.create_client("F", 3, "month", traffic_limit=100)
    monkeypatch.undo()
    assert _counts(services) == before, "после отказа посередине остался профиль"


def test_a_failed_pause_credit_leaves_no_profile_without_it(services, monkeypatch):
    """Счёт приостановки первого оплаченного периода пишется в той же
    транзакции, что профиль: отказ записи счёта не оставляет годового профиля
    с нулевым счётом."""
    before = _counts(services)

    def boom(*a, **k):
        raise RuntimeError("DUMMY write failure")
    monkeypatch.setattr(services.agent.subscription.store, "balance_put", boom)
    with pytest.raises(RuntimeError):
        services.create_client("C", 3, "year")
    monkeypatch.undo()
    assert _counts(services) == before, "профиль остался без счёта приостановки"
