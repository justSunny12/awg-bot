"""Каталог событий и сигналов (`proto/events.toml`) и его загрузчик (`proto/events_load.py`).

Загрузчик принимает собранный каталог поставки и отвергает запись не по шапке каталога — с именем
записи в отказе. Цена ошибки: запись, которую загрузчик пропустил, ломается уже у человека —
кнопка, нить или срок не те, событие уходит не тем людям, «один раз» держит не тот модуль; запись,
которую он отверг зря, роняет старт агента целиком.
"""
from __future__ import annotations

import tomllib

import pytest

from awgbot.agent import roles
from awgbot.proto import events, events_load, events_types

SHIPPED = tomllib.loads(events_load.PATH.read_text(encoding="utf-8"))
EVENTS = [n for n in SHIPPED if n.startswith("evt_")]
SIGNALS = [n for n in SHIPPED if n.startswith("sig_")]

BASE = '''
[evt_health_probe_failed]
owner = "agent.health"
audience = ["admin"]
ttl = "24h"
thread = "probe:{n}"
{extra}
[evt_health_probe_failed.fields]
n = "int"
reason = "reason_code"
os = "os_text?"
{fields}
'''


def record(extra: str = "", fields: str = "") -> str:
    return BASE.replace("{extra}", extra).replace("{fields}", fields)


# ── каталог поставки ─────────────────────────────────────────────────────────

def test_the_shipped_catalog_loads_with_every_record():
    """Каталог поставки — тот, с которым стартует агент: отказ загрузки — роль не стартует."""
    loaded = events_load.load_all()
    assert set(loaded.events) == set(EVENTS) and set(loaded.signals) == set(SIGNALS), \
        "загрузчик потерял или выдумал записи каталога"
    assert dict(events_load.load()) == dict(loaded.events), "события каталога не те, что в каталоге целиком"


def test_there_are_only_events_and_signals():
    """Два класса записей и ничего третьего (шапка каталога)."""
    assert set(SHIPPED) == set(EVENTS) | set(SIGNALS), "в каталоге запись не evt_ и не sig_"
    assert EVENTS and SIGNALS


def test_events_go_by_area_and_name_and_signals_after_them():
    """Порядок записей — шапка: события по областям `AREAS`, внутри — по имени; сигналы — после."""
    names = list(SHIPPED)
    assert names.index(SIGNALS[0]) > names.index(EVENTS[-1]), "сигнал среди событий"

    def area(name: str) -> str:
        return name.split("_")[1]

    keys = [(events.AREAS.index(area(n)), n) for n in EVENTS]
    assert keys == sorted(keys), "события не в порядке областей и имён"


def test_every_owner_is_a_module_of_a_role_or_the_kernel():
    """Владелец записи выпускает её; владелец, которого нет в ролях, — запись без места выпуска."""
    modules = set(roles.SERVER_ORDER) | set(roles.GATEWAY_ORDER) | {"kernel"}
    wrong = {n: r.get("owner") for n, r in SHIPPED.items()
             if not (isinstance(r.get("owner"), str) and r["owner"].startswith("agent.")
                     and r["owner"].removeprefix("agent.") in modules)}
    assert wrong == {}, "владельцы записей не модули ролей"


def test_the_kernel_owns_exactly_its_one_place_of_emission():
    """Вне модулей выпускает только сбор замечаний при запуске; уборка журнала действий человеку не
    сообщается — события у неё нет."""
    kernel = sorted(n for n, r in SHIPPED.items() if r.get("owner") == "agent.kernel")
    assert kernel == ["evt_health_startup_remarks"]
    assert SHIPPED["evt_health_startup_remarks"]["fields"] == {"remarks": "list<remark>"}


def test_every_event_names_its_audience_and_every_field_kind_is_known():
    no_audience = [n for n in EVENTS if not SHIPPED[n].get("audience")]
    assert no_audience == [], "событие без адресатов"
    unknown = [(n, f, k) for n in SHIPPED for f, k in SHIPPED[n].get("fields", {}).items()
               if not events_types.known_type(k)]
    assert unknown == [], "вид поля вне перечня видов"


def test_a_signal_carries_only_owner_and_fields():
    extra = {n: sorted(set(SHIPPED[n]) - {"owner", "fields"}) for n in SIGNALS}
    assert {n: v for n, v in extra.items() if v} == {}, "у сигнала поля события"


def test_fields_longer_than_a_queue_row_are_not_by_the_catalog():
    """Поля длиннее записи очереди (`FieldsJson`) — не по каталогу: событие уходит запасным шаблоном без полей, а не
    ложится в очередь строкой, которая ломает чтение всей пачки."""
    import typing
    from awgbot.agent.notify.eventq.model import FieldsJson
    from awgbot.proto.events_records import FIELDS_MAX, field_problem
    from awgbot.proto.types import Max
    assert [a.n for a in typing.get_args(FieldsJson)[1:] if isinstance(a, Max)] == [FIELDS_MAX]
    room = FIELDS_MAX - len('{"body": ""}')
    assert field_problem({"body": "str"}, {"body": "x" * room}) is None
    assert field_problem({"body": "str"}, {"body": "x" * (room + 1)}) is not None


def test_the_settings_signal_and_refusal_are_the_settings_modules():
    assert SHIPPED["sig_settings_changed"] == {"owner": "agent.settings", "fields": {"keys": "list<str>"}}
    refused = SHIPPED["evt_service_settings_refused"]
    assert refused["owner"] == "agent.settings" and set(refused["variants"]) == {"start", "edit", "fixed"}


@pytest.mark.parametrize("name", EVENTS[:40])
def test_shipped_names_and_variants_are_known_to_the_constants(name):
    """`events.problem` знает каждую пару каталога, `events.name` пишет её через точку."""
    variants = SHIPPED[name].get("variants") or [""]
    for v in variants:
        assert events.problem(name, v) is None, f"{name}.{v} не из каталога для events.problem"
        assert events.name(name, v) == (f"{name}.{v}" if v else name)
    assert events.problem(name, "no_such_variant") == "variant"
    assert events.problem(name + "_x") == "kind"


@pytest.mark.parametrize("name", SIGNALS)
def test_a_shipped_signal_is_a_constant_and_not_a_pair_of_an_event(name):
    """Имя сигнала — константа того же написания; парой события (`events.problem`) сигнал не назвать."""
    assert getattr(events, name) == name
    assert events.problem(name) == "kind"


def test_every_sample_fits_its_kind():
    """Образец вида проходит проверку вида — на образцах держится сторож шаблонов показа."""
    for kind, value in events_types.SAMPLES.items():
        assert events_types.fits(kind, value) is True, f"образец вида {kind} не проходит fits"
        assert events_types.fits(f"list<{kind}>", [value, value]) is True


@pytest.mark.parametrize("kind, value", [
    ("int", True), ("int", "3"), ("str", 3), ("bool", 1), ("bytes_count", -1), ("duration", -5),
    ("moment", "2026-01-15 12:00"), ("moment", "2026-01-15T12:00:00"), ("address", "10.0.0.300"),
    ("net", "192.0.2.1/24"), ("ifname", ""), ("ifname", "-awg0"), ("ifname", "awg 0"), ("ifname", "awg0;id"),
    ("ifname", "a" * 16), ("ifname", 0),
    ("op_name", "route"), ("op_name", "Route.put"), ("reason_code", "route.domains_put"), ("reason_code", "Bad Code"),
    ("os_text", "line\nnext"), ("os_text", "x" * 501),
    ("version", "v5"), ("actor", "root"), ("profile", {"id": 0, "name": "x"}), ("profile", {"id": 3}),
    ("fleet_stay", {"slot": {"id": 1}, "version": "5.0.1"}), ("fleet_stay", {"version": "5.0.1", "why": "gateway"}),
    ("slot", {"id": 1, "name": "x", "extra": 1}), ("setting_flaw", {"file": "a", "key": "b", "why": "range"}),
    ("list<int>", [1, "2"]), ("list<int>", 1),
])
def test_a_value_not_of_its_kind_does_not_fit(kind, value):
    assert events_types.fits(kind, value) is False, f"{value!r} принят видом {kind}"


@pytest.mark.parametrize("kind, value", [
    ("op_name", "route.domains_put"),
    ("op_name", "gw.mon.push"),
])
def test_an_operation_name_fits_its_kind(kind, value):
    assert events_types.fits(kind, value) is True


@pytest.mark.parametrize("value", ["awg0", "awg-gw1", "wg_1.2", "a" * 15])
def test_an_interface_name_fits_its_kind(value):
    assert events_types.fits("ifname", value) is True
    assert events_types.fits("ifname?", value) is True


def test_the_shipped_records_named_in_the_header_use_these_kinds():
    """Операция, на которой встала сверка, — имя с точкой."""
    assert SHIPPED["evt_regionalRouting_apply_failed"]["fields"]["op"] == "op_name"
    assert events_load.sample_problems(events_load.load()) == (), "образец каталога не своего вида"


def test_an_optional_part_of_a_record_may_be_absent():
    assert events_types.fits("gw_doc_note", {"code": "uplink_recover_failed"}) is True
    assert events_types.fits("gw_doc_note", {"code": "env_failed", "os": "DUMMY", "names": "lan_mode, link",
                                             "reason": "link_down", "key": "no_handshake", "n": 90}) is True
    assert events_types.fits("gw_doc_note", {"code": "env_failed", "n": "90"}) is False
    assert events_types.fits("binding", {"provider": "telegram", "subject": "1", "name": "x"}) is True


# ── загрузчик: запись по шапке ───────────────────────────────────────────────

def test_a_record_by_the_header_is_accepted():
    loaded = events_load.parse(record())
    assert list(loaded) == ["evt_health_probe_failed"]


@pytest.mark.parametrize("text", [
    record('live = "probe:{n}"\nlive_end = true'),
    record('after_ack = "health.probe_told"\nafter_fail = "health.probe_told"').replace('ttl = "24h"', 'ttl = "none"'),
    record('once = "health.probe_said"'),
    record('variants = ["a", "b"]\n[evt_health_probe_failed.variant.b]\nurgency = "silent"\nlive_end = false'),
    record('actions = ["open:menu", "do:repair"]\ndedup = "{n}:{reason}"\nescalate = "mail:15m"\nmail_now = true'),
    record('mail_always = true\ndigest = "health"\nclears = false\nurgency = "critical"\ndedup = "{n}"'),
    record('', 'at = "moment"').replace('ttl = "24h"', 'ttl = "until:at"'),
    record('', 'why = "list<reason_code>"'),
    '[sig_health_changed]\nowner = "agent.health"\n[sig_health_changed.fields]\nby = "actor"\nkeys = "list<str>"\n',
    '[evt_gateway_probe_failed]\nowner = "agent.slots"\nside = "server"\naudience = ["admin"]\nttl = "none"\n',
    record().replace("probe:{n}", "gwlink:{n}"),
    record('dedup = "{n}gw1"\nlive = "gw:{n}"'),
    record().replace("probe:{n}", "gw1x:{n}"),
    record('dedup = "gw0:{n}"'),
    record('variants = ["' + 'v' * 48 + '"]'),
])
def test_records_using_the_fields_of_the_header_are_accepted(text):
    got = events_load.parse_all(text)
    assert got.events or got.signals, "запись по шапке отвергнута"



@pytest.mark.parametrize("kind, variant, ok", [
    ("evt_health_probe_failed", "", True),
    ("evt_health_probe_failed", "a_1", True),
    ("evt_health_probe_failed", "v" * 48, True),
    ("evt_health_probe_failed", "v" * 49, False),
    ("evt_health_probe_failed", "A", False),
    ("evt_health_probe_failed", "a b", False),
    ("evt_Health_probe", "", False),
    ("sig_health_changed", "", False),
    ("evt_health_" + "x" * 37, "", True),
    ("evt_health_" + "x" * 38, "", False),
    ("evt_health_probe\nfailed", "", False),
])
def test_the_form_of_a_name_and_a_variant_from_another_host_is_the_form_of_the_catalog(kind, variant, ok):
    assert events_load.well_formed(kind, variant) is ok


def test_a_variant_without_its_own_term_lives_as_its_record_whatever_its_urgency():
    text = record('dedup = "{n}"\nvariants = ["a", "b"]\n[evt_health_probe_failed.variant.a]\nurgency = "silent"\n'
                  '[evt_health_probe_failed.variant.b]\nurgency = "critical"\nttl = "none"')
    got = events_load.parse(text)["evt_health_probe_failed"]
    assert got.resolved("a").ttl == got.resolved("").ttl and got.resolved("a").ttl.kind == "span"
    assert got.resolved("b").ttl.kind == "none"


def test_an_owner_action_with_a_term_and_an_urgent_thread_without_a_limit_are_refused_by_name():
    with pytest.raises(events_load.EventsError, match="evt_health_probe_failed: ttl"):
        events_load.parse(record('after_ack = "health.probe_told"'))
    with pytest.raises(events_load.EventsError, match="evt_health_probe_failed: variant.a.ttl"):
        events_load.parse(record('after_fail = "health.probe_told"\nvariants = ["a"]\n'
                                 '[evt_health_probe_failed.variant.a]\nttl = "1h"').replace('ttl = "24h"', 'ttl = "none"'))
    with pytest.raises(events_load.EventsError, match="evt_health_probe_failed: urgency"):
        events_load.parse(record('urgency = "critical"'))
    assert events_load.parse(record('urgency = "critical"\nonce = "health.probe_said"'))
    assert events_load.parse(record('urgency = "critical"\nclears = true'))


def test_every_shipped_record_with_an_owner_action_has_no_term():
    loaded = events_load.load()
    acting = [(k, v) for k, r in loaded.items() for v in ("", *r.variants)
              if r.resolved(v).after_ack or r.resolved(v).after_fail]
    assert acting and all(loaded[k].resolved(v).ttl.kind == "none" for k, v in acting)


def test_every_shipped_record_names_its_term():
    assert [n for n in EVENTS if "ttl" not in SHIPPED[n]] == [], "запись поставки без срока жизни"


@pytest.mark.parametrize("text, what", [
    (record('colour = "red"'), "неизвестное поле записи"),
    (record('stage = 0'), "поля stage нет в 5.x"),
    (record('renamed_from = ["evt_health_old"]'), "прежних имён в каталоге 5.x нет"),
    (record().replace('audience = ["admin"]', 'audience = ["root"]'), "роль адресата не из перечня"),
    (record().replace('audience = ["admin"]\n', ''), "событие без audience"),
    (record().replace('owner = "agent.health"\n', ''), "событие без owner"),
    (record().replace('n = "int"', 'n = "integer"'), "вид поля не из перечня"),
    (record().replace('n = "int"', 'n = "list<list<int>>"'), "вложенный перечень"),
    (record().replace('n = "int"', 'n = "actor"'), "вид actor — только в сигналах"),
    (record().replace('probe:{n}', 'probe:{m}'), "подстановка не из полей"),
    (record().replace('probe:{n}', 'probe:{os}'), "os_text в шаблоне ключа"),
    (record('dedup = "{note}"', 'note = "setting_flaw"'), "составной вид в шаблоне ключа"),
    (record().replace('reason = "reason_code"', 'reason = "str"'), "поле-причина не reason_code"),
    (record('', 'cause_why = "str"'), "поле *_why не reason_code"),
    (record('', 'why = "list<str>"'), "поле-причина перечнем не кодов"),
    (record('live_end = true'), "live_end без live"),
    (record('after_ack = "peers.told"'), "after_ack модуля не из owner"),
    (record('after_fail = "peers.told"'), "after_fail модуля не из owner"),
    (record('once = "peers.said"'), "once модуля не из owner"),
    (record('once = "state:probe_said"'), "once в прежней форме state:<ключ>"),
    (record().replace('ttl = "24h"', 'ttl = "soon"'), "срок не по форме"),
    (record().replace('ttl = "24h"', 'ttl = "until:n"'), "срок по полю не вида moment"),
    (record('', 'at = "moment?"').replace('ttl = "24h"', 'ttl = "until:at"'), "срок по необязательному полю"),
    (record().replace('ttl = "24h"\n', ''), "событие без ttl"),
    (record().replace('ttl = "24h"', 'ttl = "day"'), "срока «до конца суток» нет"),
    (record('variants = ["a"]\n[evt_health_probe_failed.variant.a]\nttl = "day"'), "срок варианта «до конца суток»"),
    (record('urgency = "loud"'), "срочность не из перечня"),
    (record('actions = ["go:menu"]'), "кнопка не open/do"),
    (record('escalate = "sms:15m"'), "эскалация не письмом"),
    (record('variants = ["a"]\n[evt_health_probe_failed.variant.b]\nurgency = "silent"'), "вариант не из перечня"),
    (record('variants = ["a"]\n[evt_health_probe_failed.variant.a]\nclears = true'), "поле варианта не из перечня"),
    (record('clears = true\nvariants = ["a"]\n[evt_health_probe_failed.variant.a]\nthread = ""'),
     "отбой варианта без нити"),
    (record('variants = ["a"]\n[evt_health_probe_failed.variant.a]\nthread = "probe:{m}"'),
     "нить варианта с подстановкой не из полей"),
    (record('side = "gateway"'), "сторона шлюза вне области gateway"),
    (record('side = "both"'), "сторона не из перечня вне области gateway"),
    (record().replace("evt_health_probe_failed", "evt_gateway_probe_failed"), "область gateway без side"),
    (record().replace("evt_health_probe_failed", "evt_Health_probe_failed"), "имя не по форме"),
    (record().replace("probe:{n}", "gw1:{n}"), "нить с семейством ключа события шлюза"),
    (record().replace("probe:{n}", "gw7"), "нить без подстановок с семейством ключа события шлюза"),
    (record().replace("probe:{n}", "gw{n}:x"), "семейство нити с подстановкой"),
    (record().replace("probe:{n}", "{n}"), "нить из одной подстановки"),
    (record('live = "gw12{n}"'), "обновляемое сообщение с подстановкой в семействе"),
    (record('live = "g{n}"'), "обновляемое сообщение с подстановкой в семействе после буквы"),
    (record('variants = ["a"]\n[evt_health_probe_failed.variant.a]\nthread = "gw1:{n}"'),
     "нить варианта с семейством ключа события шлюза"),
    (record('variants = ["' + 'v' * 49 + '"]'), "вариант длиннее предела"),
    ('[sig_health_changed]\nowner = "agent.health"\naudience = ["admin"]\n', "сигнал с полями события"),
    ('[sig_health_changed]\nowner = "agent.health"\nttl = "24h"\n', "сигнал со сроком"),
    ('[sig_health_changed]\n[sig_health_changed.fields]\nkeys = "list<str>"\n', "сигнал без owner"),
    ('[sig_Health]\nowner = "agent.health"\n', "имя сигнала не по форме"),
    ('[ping_health_x]\nowner = "agent.health"\n', "запись не evt_ и не sig_"),
    ("[evt_health_probe_failed\nowner =", "TOML не разбирается"),
])
def test_a_record_out_of_the_header_is_refused_with_its_name(text, what):
    with pytest.raises(events_load.EventsError) as e:
        events_load.parse(text)
    name = text.split("]", 1)[0].lstrip("\n[").split(".", 1)[0]
    if "TOML" not in what:
        assert name in str(e.value), f"отказ ({what}) не называет запись: {e.value}"


def test_a_record_of_a_shared_module_may_be_marked_as_the_server_side():
    """Запись общего модуля, которую выпускает только сервер, помечается `side = "server"` вне области gateway —
    приём событий шлюза её не берёт."""
    assert events_load.parse(record('side = "server"'))["evt_health_probe_failed"].side == "server"
    assert events_load.parse(record())["evt_health_probe_failed"].side == ""


ALWAYS_HEAD = """
[evt_health_probe_failed]
owner = "agent.health"
ttl = "24h"
mail_always = true
"""


@pytest.mark.parametrize("tail", [
    'audience = ["admin", "user"]\n',
    'audience = ["admin"]\nvariants = ["a"]\n[evt_health_probe_failed.variant.a]\naudience = ["admin", "user"]\n',
])
def test_a_letter_always_to_anyone_but_the_administrator_is_refused(tail):
    """Письмо «всегда» уходит только администратору: у записи с другими адресатами оно молча не ушло бы."""
    with pytest.raises(events_load.EventsError, match="mail_always"):
        events_load.parse_all(ALWAYS_HEAD + tail)


def test_a_letter_always_to_the_administrator_loads_and_the_shipped_records_with_it_do_too():
    events_load.parse_all(record("mail_always = true"))
    shipped = events_load.load_all().events
    always = [(n, v) for n, r in shipped.items() for v in ("", *r.variants) if r.resolved(v).mail_always]
    assert always, "в каталоге поставки нет писем «всегда» — проверка ни о чём"
    assert all(set(shipped[n].resolved(v).audience) == {"admin"} for n, v in always)
