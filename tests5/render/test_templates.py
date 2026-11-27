"""Реестр шаблонов событий: загрузка целиком и шаблоны смены предела трафика и дат периода.

Цена ошибки: `load()` падает на первом же шаблоне, названном не по каталогу, — бот не находит
ни одного шаблона, и каждое уведомление уходит запасной строкой с именем события (а без отката
реестра повтор загрузки падает уже на «назван дважды» навсегда); смена предела
трафика или дат подписки, выпущенная своим событием, без шаблона доходит до владельца той же
запасной строкой вместо прежних слов.
"""
from __future__ import annotations

import sys
from datetime import timedelta, timezone

import pytest

from awgbot.proto import events as ev
from awgbot.render import events, moment
from awgbot.render.events import Template, TemplateError
from awgbot.render.subscription import period_changed_notice
from awgbot.render.traffic import traffic_limit_changed_notice
from awgbot.render.units import _BYTES_PER_GB

TZ = timezone(timedelta(hours=5))
PROFILE = {"id": 7, "name": "Ксюша"}


def _registered(kind: str) -> Template:
    """Шаблон события без вариантов для владельца: модуль области уже импортирован выше, и его
    декоратор назвал тройку при импорте — без `load()`, который зовёт все модули сразу."""
    return events._REGISTRY[(kind, "", "user")]


def test_all_template_modules_load_against_the_catalog():
    events.load()
    events.load()
    assert set(events.registered()) <= set(events.triples())


@pytest.fixture
def fresh(monkeypatch):
    """Реестр и модули шаблонов как до первой загрузки; после теста — прежние объекты на месте."""
    events.load()
    whole = dict(events._REGISTRY)
    monkeypatch.setattr(events, "_REGISTRY", {})
    monkeypatch.setattr(events, "_loaded", [])
    monkeypatch.setattr(events, "_stale", set())
    names = [n for n in sys.modules if n.startswith("awgbot.render.") and n != "awgbot.render.events"]
    for name in sorted(names, reverse=True):                 # вложенные — раньше своего пакета
        parent, _, leaf = name.rpartition(".")
        monkeypatch.delattr(sys.modules[parent], leaf, raising=False)
        monkeypatch.delitem(sys.modules, name)
    return whole


def test_a_failed_load_leaves_no_half_registry_and_repeats_with_the_same_refusal(fresh, monkeypatch):
    """Модуль, упавший на середине, уже назвал первые тройки: повтор не спотыкается о них «дважды»."""
    removed = ev.evt_device_removed
    monkeypatch.setattr(ev, "evt_device_removed", "evt_absent_from_catalog")
    for _ in range(2):
        with pytest.raises(TemplateError, match="имени нет"):
            events.load()
        assert not events._loaded
    with pytest.raises(TemplateError, match="имени нет"):
        events.registered()                                  # половину реестра не отдаёт
    assert events._REGISTRY, "модуль до упавшего уже назвал свои тройки — повтор их переназывает"
    monkeypatch.setattr(ev, "evt_device_removed", removed)
    events.load()
    assert set(events.registered()) == set(fresh)
    with pytest.raises(TemplateError, match="дважды"):          # настоящий дубль после загрузки — отказ
        events.template(ev.evt_device_removed, variants=["by_owner"], roles=["holder"])(lambda s: "")


@pytest.mark.parametrize("before, after", [(0, 100 * _BYTES_PER_GB), (50 * _BYTES_PER_GB, 0),
                                           (50 * _BYTES_PER_GB, 75 * _BYTES_PER_GB)])
def test_the_traffic_limit_change_reads_as_before(before, after):
    fields = {"profile": PROFILE, "before": before, "after": after}
    got = _registered(ev.evt_traffic_limit_changed).marked(fields, TZ)
    assert got == traffic_limit_changed_notice(before, after)


def test_the_traffic_limit_change_goes_to_the_owner_only():
    assert [k for k in events._REGISTRY if k[0] == ev.evt_traffic_limit_changed] == \
        [(ev.evt_traffic_limit_changed, "", "user")]


@pytest.mark.parametrize("end", ["2026-11-29T18:00:00+00:00", "2027-10-15T00:00:00+00:00"])
def test_the_period_change_reads_as_before(end):
    at = "2026-11-27T10:00:00+00:00"
    fields = {"profile": PROFILE, "end": end, "at": at}
    got = _registered(ev.evt_subscription_period_changed).marked(fields, TZ)
    words = moment.fmt_end_ui(moment.parse_iso(end, TZ), TZ, moment.parse_iso(at, TZ))
    assert got == period_changed_notice(words)


def test_the_period_without_an_end_reads_as_open_ended():
    fields = {"profile": PROFILE, "at": "2026-11-27T10:00:00+00:00"}
    assert _registered(ev.evt_subscription_period_changed).marked(fields, TZ) == period_changed_notice(None)


def test_the_profile_terms_change_keeps_only_the_device_limit():
    """Предел трафика и даты периода — свои события; у смены условий профиля — только места."""
    import awgbot.render.profile  # noqa: F401 — модуль называет свои шаблоны при импорте
    assert {k[1] for k in events._REGISTRY if k[0] == ev.evt_profile_terms_changed} == {"device_limit"}
