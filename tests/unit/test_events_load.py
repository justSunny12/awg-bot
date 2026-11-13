"""Загрузчик каталога событий (`awgbot/proto/events_load.py`): формат записи
проверяется при загрузке целиком, решения варианта — общая часть записи с его
уточнениями, образец полей проходит схему.

Цена ошибки: запись с опечаткой в роли или типе поля загрузилась — событие
уходит не тому адресату или с полем, которое нечем показать; уточнение
варианта молча не применилось — срочное событие приходит без звука; шаблон
нити с подстановкой не из полей — замещение в очереди падает в работе, а не
при загрузке.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from awgbot.proto import events as ev
from awgbot.proto import events_load as el
from awgbot.proto import events_types as et

pytestmark = pytest.mark.unit

FULL = '''
[evt_gateway_restore_failed]
side = "server"
variants = ["not_release", "github_down"]
audience = ["admin"]
urgency = "critical"
thread = "gateway_restore:{slot}"
dedup = "{slot}:{version}:{variant}"
once = "state:update_notified_tag"
escalate = "mail:15m"
mail_now = true
actions = ["open:slot"]
after_ack = "fleet.rolled_told"
digest = "gateway"
[evt_gateway_restore_failed.fields]
slot = "slot"
version = "version"
names = "list<str>"
[evt_gateway_restore_failed.variant.github_down]
urgency = "silent"
audience = ["admin", "user"]
mail_now = false
escalate = ""
actions = []
fields = { host = "str", due = "moment" }
[evt_gateway_restore_failed.sample]
host = "example.org"

[evt_gateway_restored]
side = "server"
audience = ["admin"]
thread = "gateway_restore:{slot}"
clears = true
[evt_gateway_restored.fields]
slot = "slot"

[evt_health_bare]
'''


def _one(body: str, kind: str = "evt_health_x") -> el.Record:
    return el.parse(f"[{kind}]\n{body}")[kind]


# ── поставка ─────────────────────────────────────────────────────────────────

def test_the_shipped_catalog_loads_and_names_the_same_events_as_the_constants():
    catalog = el.catalog()
    assert set(catalog) == set(ev.CATALOG)
    assert all(catalog[kind].variants == tuple(ev.CATALOG[kind]) for kind in catalog)
    assert el.catalog() is catalog, "каталог читается с диска повторно"


def test_every_shipped_sample_fits_its_schema():
    for kind, record in el.catalog().items():
        for variant in ("",) + record.variants:
            one = record.resolved(variant)
            assert el.check_fields(one, record.sample(variant)) is None, one.name


# ── разбор записи ────────────────────────────────────────────────────────────

def test_a_full_record_is_read_field_by_field():
    rec = el.parse(FULL)["evt_gateway_restore_failed"]
    base = rec.resolved("not_release")
    assert (rec.area, rec.side, rec.variants, rec.complete) == ("gateway", "server", ("not_release", "github_down"), True)
    assert (base.audience, base.urgency, base.mail_now, base.clears) == (("admin",), "critical", True, False)
    assert base.ttl == el.Ttl("span", span=timedelta(hours=24)), "срок критичного по умолчанию"
    assert base.escalate == timedelta(minutes=15) and base.once == "update_notified_tag"
    assert base.actions == ("open:slot",) and base.after_ack == "fleet.rolled_told" and base.digest == "gateway"
    assert dict(base.fields) == {"slot": "slot", "version": "version", "names": "list<str>"}
    assert base.thread is not None and base.thread.family == "gateway_restore" and base.name.endswith(".not_release")


def test_a_variant_refines_only_what_it_names():
    rec = el.parse(FULL)["evt_gateway_restore_failed"]
    one = rec.resolved("github_down")
    assert (one.audience, one.urgency, one.mail_now, one.escalate, one.actions) == (
        ("admin", "user"), "silent", False, None, ())
    assert one.ttl == el.Ttl("day"), "срок считается по срочности варианта, когда запись его не называет"
    assert dict(one.fields) == {"slot": "slot", "version": "version", "names": "list<str>", "host": "str",
                                "due": "moment"}
    assert one.thread == rec.resolved("not_release").thread and one.once == "update_notified_tag"


def test_keys_are_built_from_fields_and_the_variant():
    rec = el.parse(FULL)["evt_gateway_restore_failed"]
    one = rec.resolved("github_down")
    fields = rec.sample("github_down")
    assert one.thread is not None and one.dedup is not None
    assert one.thread.key(fields) == "gateway_restore:1", "у ссылки в ключ идёт номер"
    assert one.dedup.key(fields, "github_down") == "1:5.0.0:github_down"


def test_the_sample_takes_type_defaults_and_the_record_overrides():
    rec = el.parse(FULL)["evt_gateway_restore_failed"]
    sample = rec.sample("github_down")
    assert sample["host"] == "example.org" and set(sample) == set(rec.resolved("github_down").fields)
    assert "host" not in rec.sample("not_release")
    for kind in et.TYPES:
        assert et.fits(kind, et.sample_of(kind)) and et.fits(f"list<{kind}>", et.sample_of(f"list<{kind}>")), kind


def test_a_record_without_audience_is_incomplete_and_names_nobody():
    rec = el.parse(FULL)["evt_health_bare"]
    assert rec.complete is False and rec.resolved().audience == () and rec.variants == ()
    assert rec.resolved().digest == "health" and rec.resolved().ttl == el.Ttl("span", span=timedelta(hours=6))


def test_an_unknown_variant_is_refused():
    with pytest.raises(el.EventsError):
        el.parse(FULL)["evt_gateway_restore_failed"].resolved("no_such")


# ── отказы формата ───────────────────────────────────────────────────────────

BAD = {
    "unknown_field": ("evt_health_x", 'colour = "red"'),
    "name_shape": ("evt_Health_x", ""),
    "name_long": ("evt_health_" + "x" * 40, ""),
    "area": ("evt_weather_changed", ""),
    "side_missing": ("evt_gateway_x", 'audience = ["admin"]'),
    "side_foreign": ("evt_health_x", 'side = "server"'),
    "side_value": ("evt_gateway_x", 'side = "client"'),
    "variant_shape": ("evt_health_x", 'variants = ["Bad"]'),
    "variant_twice": ("evt_health_x", 'variants = ["a", "a"]'),
    "role": ("evt_health_x", 'audience = ["root"]'),
    "audience_empty": ("evt_health_x", "audience = []"),
    "urgency": ("evt_health_x", 'urgency = "loud"'),
    "ttl_shape": ("evt_health_x", 'ttl = "soon"'),
    "ttl_until_no_field": ("evt_health_x", 'ttl = "until:end"'),
    "ttl_until_not_moment": ("evt_health_x", 'ttl = "until:end"\n[evt_health_x.fields]\nend = "str"'),
    "thread_hole": ("evt_health_x", 'thread = "a:{slot}"'),
    "thread_list_hole": ("evt_health_x", 'thread = "a:{names}"\n[evt_health_x.fields]\nnames = "list<str>"'),
    "thread_brace": ("evt_health_x", 'thread = "a:{slot"'),
    "clears_without_thread": ("evt_health_x", "clears = true"),
    "once_shape": ("evt_health_x", 'once = "update_notified_tag"'),
    "escalate_shape": ("evt_health_x", 'escalate = "15m"'),
    "escalate_long": ("evt_health_x", 'escalate = "mail:2d"'),
    "mail_now_type": ("evt_health_x", 'mail_now = "yes"'),
    "action_verb": ("evt_health_x", 'actions = ["destroy:slot"]'),
    "action_shape": ("evt_health_x", 'actions = ["open"]'),
    "after_ack_shape": ("evt_health_x", 'after_ack = "told"'),
    "digest_shape": ("evt_health_x", 'digest = "a b"'),
    "stage_negative": ("evt_health_x", "stage = -1"),
    "stage_type": ("evt_health_x", "stage = true"),
    "field_type": ("evt_health_x", '[evt_health_x.fields]\ncode = "secret"'),
    "field_nested_list": ("evt_health_x", '[evt_health_x.fields]\nrows = "list<list<str>>"'),
    "field_name": ("evt_health_x", '[evt_health_x.fields]\nBad = "str"'),
    "field_named_variant": ("evt_health_x", '[evt_health_x.fields]\nvariant = "str"'),
    "override_unknown_variant": ("evt_health_x", 'variants = ["a"]\n[evt_health_x.variant.b]\nurgency = "silent"'),
    "override_foreign_field": ("evt_health_x", 'variants = ["a"]\n[evt_health_x.variant.a]\nthread = "t"'),
    "override_field_retyped": ("evt_health_x", 'variants = ["a"]\n[evt_health_x.fields]\nn = "int"\n'
                                               '[evt_health_x.variant.a]\nfields = { n = "str" }'),
    "dedup_optional_hole": ("evt_health_x", 'dedup = "a:{n}"\n[evt_health_x.fields]\nn = "int?"'),
    "sample_unknown_field": ("evt_health_x", '[evt_health_x.sample]\nn = 1'),
    "sample_wrong_type": ("evt_health_x", '[evt_health_x.fields]\nn = "int"\n[evt_health_x.sample]\nn = "one"'),
    "renamed_shape": ("evt_health_x", 'renamed_from = ["old"]'),
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_a_record_out_of_format_is_refused_with_its_name(case):
    kind, body = BAD[case]
    with pytest.raises(el.EventsError) as e:
        _one(body, kind)
    assert kind in str(e.value)


def test_a_former_name_cannot_stay_in_the_catalog_or_belong_to_two_records():
    with pytest.raises(el.EventsError):
        el.parse('[evt_health_a]\nrenamed_from = ["evt_health_b"]\n[evt_health_b]\n')
    with pytest.raises(el.EventsError):
        el.parse('[evt_health_a]\nrenamed_from = ["evt_health_old"]\n[evt_health_b]\nrenamed_from = ["evt_health_old"]\n')
    assert el.parse('[evt_health_a]\nrenamed_from = ["evt_health_old"]\n')["evt_health_a"].renamed_from == (
        "evt_health_old",)


def test_broken_toml_is_an_events_error():
    with pytest.raises(el.EventsError):
        el.parse("[evt_health_x\n")


# ── значения полей ───────────────────────────────────────────────────────────

FITS = [
    ("int", 0, True), ("int", True, False), ("int", "1", False),
    ("bytes_count", 0, True), ("bytes_count", -1, False),
    ("duration", 90, True), ("duration", 1.5, False),
    ("bool", False, True), ("bool", 0, False),
    ("moment", "2026-01-15T12:00:00+03:00", True), ("moment", "2026-01-15T12:00:00", False), ("moment", 1, False),
    ("reason_code", "github_down", True), ("reason_code", "Github down", False),
    ("version", "5.0.0", True), ("version", "5.0.0.1", True), ("version", "v5", False),
    ("address", "", False), ("server", "DUMMY", True),
    ("profile", {"id": 1, "name": "DUMMY"}, True), ("profile", {"id": "1", "name": "DUMMY"}, False),
    ("profile", {"id": 1}, False), ("device", {"id": 1, "name": "DUMMY", "ip": "x"}, False),
    ("list<int>", [1, 2], True), ("list<int>", [1, "2"], False), ("list<int>", 1, False),
]


@pytest.mark.parametrize("kind,value,good", FITS)
def test_a_value_fits_its_type_or_does_not(kind, value, good):
    assert et.fits(kind, value) is good


def test_an_optional_field_may_be_absent_but_not_of_another_type():
    rec = _one('[evt_health_x.fields]\nn = "int"\nnote = "str?"\nrows = "list<int>?"')
    one = rec.resolved()
    assert set(rec.sample()) == {"n", "note", "rows"}, "образец несёт и необязательные поля"
    assert el.check_fields(one, {"n": 1}) is None
    assert el.check_fields(one, {"n": 1, "note": "DUMMY", "rows": [1]}) is None
    assert "note" in (el.check_fields(one, {"n": 1, "note": 2}) or "")
    assert "n" in (el.check_fields(one, {"note": "DUMMY"}) or "")


def test_fields_are_checked_against_the_schema_of_the_variant():
    rec = el.parse(FULL)["evt_gateway_restore_failed"]
    one = rec.resolved("github_down")
    good = rec.sample("github_down")
    assert el.check_fields(one, good) is None
    assert "host" in (el.check_fields(rec.resolved("not_release"), good) or ""), "поле чужого варианта — лишнее"
    assert "due" in (el.check_fields(one, {k: v for k, v in good.items() if k != "due"}) or "")
    assert "version" in (el.check_fields(one, {**good, "version": "five"}) or "")
    problem = el.check_fields(one, {**good, "version": "five"})
    assert problem is not None and "five" not in problem, "значение поля попало в слово отказа"


def test_a_thread_key_may_take_an_optional_field_and_is_empty_without_it():
    """Нить с необязательным полем: событие без поля и событие с полем — разные ключи одного семейства."""
    record = el.catalog()["evt_subscription_expired"].resolved("")
    assert record.thread is not None and record.thread.family == "subscription"
    with_device = record.thread.key({"profile": {"id": 7, "name": "A"}, "device": {"id": 11, "name": "B"}})
    other = record.thread.key({"profile": {"id": 7, "name": "A"}, "device": {"id": 12, "name": "C"}})
    without = record.thread.key({"profile": {"id": 7, "name": "A"}})
    assert (with_device, other, without) == ("subscription:7:11", "subscription:7:12", "subscription:7:")
