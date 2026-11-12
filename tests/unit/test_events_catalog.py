"""Каталог событий: записи `awgbot/proto/events.toml` и модуль констант
`awgbot/proto/events.py`, который из них собран.

Источник — файл каталога; модуль констант — вывод генератора `tests/eventsgen.py`,
сверяемый здесь текстом. Формат записи проверяет загрузчик (`events_load.py`,
тесты — `test_events_load.py`); здесь — то, что видно только на каталоге целиком:
константы и записи совпадают, образцы полей проходят схему, у отбоя есть кого
отбивать, отметка «один раз» держится ключом владельца, выпущенное имя не
пропадает, неполных записей не становится больше.

Каждый сторож проверен на подложенном нарушении рядом с собой: сторож, который
не может покраснеть, ничего не сторожит.

Цена ошибки: модуль поправили руками мимо каталога — константа есть, записи нет,
и выпуск такого события упадёт в работе; отбой без открывающего события своей
нити — замещать нечего, тревога висит; ключ «один раз» без владельца — отметку
снесёт уборка, и событие повторится; выпущенное имя исчезло — журнал и письма
прежнего выпуска называют событие, которого больше нет.
"""
from __future__ import annotations

import dataclasses
import json
import re
import types
from typing import Iterable, Mapping, Sequence

import pytest

from awgbot.proto import events as ev
from awgbot.proto import events_load as el
from awgbot.proto import events_types as et
from awgbot.proto import owners
from tests import eventsgen
from tests.archkit import ROOT

pytestmark = pytest.mark.unit

KIND = re.compile(r"evt_[a-z][A-Za-z]*(_[a-z0-9]+)+")
VARIANT = re.compile(r"[a-z0-9_]+")
KIND_MAX = 48
RELEASED = ROOT / "tests" / "fixtures" / "events_released.txt"
# записей без адресатов: только убывает; ноль — когда решения записаны у всех
INCOMPLETE_MAX = 186


# ── сторожа ──────────────────────────────────────────────────────────────────

def spelling_problems(catalog: Mapping[str, Sequence[str]], areas: Sequence[str]) -> list[str]:
    bad = []
    for kind, variants in catalog.items():
        if KIND.fullmatch(kind) is None or len(kind) > KIND_MAX:
            bad.append(f"{kind}: имя не по форме или длиннее {KIND_MAX}")
        elif kind.split("_")[1] not in areas:
            bad.append(f"{kind}: области нет в перечне")
        if len(set(variants)) != len(variants):
            bad.append(f"{kind}: вариант назван дважды")
        bad += [f"{kind}: вариант {v!r} не по форме" for v in variants if VARIANT.fullmatch(v) is None]
    return bad


def constant_problems(namespace: Mapping[str, object], records: Mapping[str, el.Record]) -> list[str]:
    consts = {name: value for name, value in namespace.items() if name.startswith("evt_")}
    bad = [f"{name}: константа равна {value!r}" for name, value in consts.items() if name != value]
    bad += [f"{name}: константа без записи каталога" for name in sorted(set(consts) - set(records))]
    bad += [f"{name}: запись без константы" for name in sorted(set(records) - set(consts))]
    catalog = namespace.get("CATALOG")
    if not isinstance(catalog, Mapping):
        return bad + ["перечня CATALOG нет"]
    want = {kind: rec.variants for kind, rec in records.items()}
    bad += [f"{kind}: в перечне {tuple(catalog.get(kind, ()))}, в записи {want.get(kind)}"
            for kind in sorted(set(catalog) | set(want)) if tuple(catalog.get(kind, ("—",))) != want.get(kind)]
    return bad


def schema_problems(records: Mapping[str, el.Record]) -> list[str]:
    bad = []
    for kind, rec in records.items():
        for variant in ("",) + rec.variants:
            one = rec.resolved(variant)
            bad += [f"{one.name}: тип {typ!r} поля {name} не из перечня"
                    for name, typ in one.fields.items() if not et.known_type(typ)]
            sample = rec.sample(variant)
            problem = el.check_fields(one, sample)
            if problem is not None:
                bad.append(f"{one.name}: образец не по схеме: {problem}")
                continue
            try:
                json.dumps(sample, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError):
                bad.append(f"{one.name}: образец не сериализуется")
    return bad


def thread_problems(records: Mapping[str, el.Record]) -> list[str]:
    families: dict[str, set[str]] = {}
    for kind, rec in records.items():
        thread = rec.resolved().thread
        if thread is not None:
            families.setdefault(thread.family, set()).add(kind)
    bad = []
    for kind, rec in records.items():
        one = rec.resolved()
        if not one.clears:
            continue
        if one.thread is None:
            bad.append(f"{kind}: отбой без нити")
        elif families.get(one.thread.family, set()) == {kind}:
            bad.append(f"{kind}: отбой нити {one.thread.family!r}, а другого события этой нити нет")
    return bad


def once_problems(records: Mapping[str, el.Record], registry: owners.Registry) -> list[str]:
    bad = []
    for kind, rec in records.items():
        key = rec.resolved().once
        if not key:
            continue
        found = registry.find_state(key)
        if found is None:
            bad.append(f"{kind}: ключа состояния {key!r} нет в реестре владения")
        elif found.retired:
            bad.append(f"{kind}: ключ состояния {key!r} снят — писателя у него нет")
    return bad


def released(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def released_problems(records: Mapping[str, el.Record], names: Iterable[str]) -> list[str]:
    former = {name for rec in records.values() for name in rec.renamed_from}
    return [f"{name}: выпущенное имя пропало из каталога (переименование — через renamed_from новой записи)"
            for name in names if name not in records and name not in former]


def incomplete(records: Mapping[str, el.Record]) -> int:
    return sum(1 for rec in records.values() if not rec.complete)


def ceiling_problem(count: int, ceiling: int) -> str | None:
    if count > ceiling:
        return (f"записей без адресатов стало {count} (потолок {ceiling}): новая запись называет "
                "адресатов (audience)")
    if count < ceiling:
        return f"адресатов записано ещё у {ceiling - count} — опусти потолок INCOMPLETE_MAX до {count}"
    return None


# ── поставка ─────────────────────────────────────────────────────────────────

def test_names_and_variants_are_spelled_by_the_rule():
    assert ev.CATALOG, "каталог пуст"
    bad = spelling_problems(ev.CATALOG, ev.AREAS)
    assert not bad, "\n".join(bad)


def test_every_constant_is_its_own_name_and_has_its_record():
    bad = constant_problems(vars(ev), el.catalog())
    assert not bad, "\n".join(bad)


def test_the_constants_module_is_the_output_of_the_generator():
    want = eventsgen.render(eventsgen.TOML.read_text(encoding="utf-8"))
    assert eventsgen.OUT == ROOT / "awgbot" / "proto" / "events.py" and eventsgen.TOML == el.PATH
    assert eventsgen.OUT.read_text(encoding="utf-8") == want, (
        "awgbot/proto/events.py — не вывод генератора: имя заводится записью events.toml, "
        "модуль пересобирает python -m tests.eventsgen")


def test_the_generated_module_names_exactly_the_records_of_the_catalog():
    ns: dict[str, object] = {}
    exec(compile(eventsgen.render(eventsgen.TOML.read_text(encoding="utf-8")), "events.py", "exec"), ns)
    assert not constant_problems(ns, el.catalog())
    assert ns["AREAS"] == ev.AREAS == eventsgen.AREAS


def test_every_sample_fits_its_schema_and_is_json():
    bad = schema_problems(el.catalog())
    assert not bad, "\n".join(bad)


def test_a_clearing_event_has_an_event_of_its_thread_to_clear():
    bad = thread_problems(el.catalog())
    assert not bad, "\n".join(bad)


def test_a_once_mark_is_a_state_key_of_the_owner_registry():
    bad = once_problems(el.catalog(), owners.load())
    assert not bad, "\n".join(bad)


def test_a_released_name_does_not_leave_the_catalog():
    names = released(RELEASED.read_text(encoding="utf-8"))
    assert all(KIND.fullmatch(name) for name in names), "в перечне выпущенных — не имя события"
    bad = released_problems(el.catalog(), names)
    assert not bad, "\n".join(bad)


def test_the_number_of_records_without_audience_only_goes_down():
    problem = ceiling_problem(incomplete(el.catalog()), INCOMPLETE_MAX)
    assert problem is None, problem


# ── сторожа краснеют на подложенном ─────────────────────────────────────────

@pytest.mark.parametrize("kind,variants", [
    ("evt_Health_x", ()), ("evt_weather_changed", ()), ("evt_health_" + "x" * 40, ()),
    ("evt_health_x", ("a", "a")), ("evt_health_x", ("Bad",)),
])
def test_the_spelling_guard_sees_a_planted_name(kind, variants):
    assert spelling_problems({kind: variants}, ev.AREAS)
    assert not spelling_problems({"evt_health_x": ("a", "b")}, ev.AREAS)


def test_the_constant_guard_sees_a_hand_edit():
    records = el.parse("[evt_health_a]\nvariants = [\"x\"]\n[evt_health_b]\n")
    good = {"evt_health_a": "evt_health_a", "evt_health_b": "evt_health_b",
            "CATALOG": {"evt_health_a": ("x",), "evt_health_b": ()}}
    assert not constant_problems(good, records)
    assert constant_problems({**good, "evt_health_a": "evt_health_b"}, records), "константа не своего имени"
    assert constant_problems({**good, "evt_health_c": "evt_health_c"}, records), "константа без записи"
    assert constant_problems({k: v for k, v in good.items() if k != "evt_health_b"}, records), "запись без константы"
    assert constant_problems({**good, "CATALOG": {"evt_health_a": ("y",), "evt_health_b": ()}}, records)
    assert constant_problems({**good, "CATALOG": {"evt_health_a": ("x",)}}, records)


def test_the_generator_guard_sees_a_record_the_module_does_not_have(tmp_path):
    toml, out = tmp_path / "events.toml", tmp_path / "events.py"
    text = eventsgen.TOML.read_text(encoding="utf-8")
    toml.write_text(text, encoding="utf-8")
    out.write_text(eventsgen.OUT.read_text(encoding="utf-8"), encoding="utf-8")
    argv = ["--toml", str(toml), "--out", str(out)]
    assert eventsgen.main(["--check", *argv]) == 0
    toml.write_text(text + "\n[evt_health_planted_fact]\n", encoding="utf-8")
    assert eventsgen.main(["--check", *argv]) == 1, "запись есть, константы нет — сверка обязана краснеть"
    assert eventsgen.main(argv) == 0 and eventsgen.main(["--check", *argv]) == 0
    assert 'evt_health_planted_fact: Final = "evt_health_planted_fact"' in out.read_text(encoding="utf-8")
    out.write_text(out.read_text(encoding="utf-8").replace('("cpu", "ram", "disk")', '("cpu",)', 1), encoding="utf-8")
    assert eventsgen.main(["--check", *argv]) == 1, "правка варианта руками — сверка обязана краснеть"


@pytest.mark.parametrize("text", [
    "[evt_weather_changed]\n", "[evt-health-x]\n", "[evt_health_x]\nvariants = \"a\"\n", "evt_health_x = 1\n",
    "[evt_health_x\n",
])
def test_the_generator_refuses_what_it_cannot_turn_into_a_module(text):
    with pytest.raises(eventsgen.GenError):
        eventsgen.render(text)


def test_the_schema_guard_sees_a_planted_sample_and_type():
    rec = el.parse('[evt_health_x]\n[evt_health_x.fields]\nn = "int"\nwho = "profile"\n')["evt_health_x"]
    assert not schema_problems({"evt_health_x": rec})
    wrong = dataclasses.replace(rec, _sample={"n": "one"})
    assert schema_problems({"evt_health_x": wrong}), "образец не своего типа"
    opaque = dataclasses.replace(rec, _sample={"who": types.MappingProxyType({"id": 1, "name": "DUMMY"})})
    assert schema_problems({"evt_health_x": opaque}), "образец не сериализуется"
    base = rec.resolved()
    secret = dataclasses.replace(base, fields={**base.fields, "code": "secret"})
    planted = dataclasses.replace(rec, _resolved={"": secret}, _sample={"code": "DUMMY"})
    assert any("не из перечня" in p for p in schema_problems({"evt_health_x": planted})), "тип вне перечня"


THREADS = '''
[evt_health_overheat]
thread = "heat:{slot}"
[evt_health_overheat.fields]
slot = "slot"
[evt_health_overheat_cleared]
thread = "heat:{slot}"
clears = true
[evt_health_overheat_cleared.fields]
slot = "slot"
'''


def test_the_thread_guard_sees_a_clearing_event_alone_in_its_thread():
    records = el.parse(THREADS)
    assert not thread_problems(records)
    alone = {k: v for k, v in records.items() if k == "evt_health_overheat_cleared"}
    assert thread_problems(alone)
    other = el.parse(THREADS.replace('thread = "heat:{slot}"\n[evt_health_overheat.fields]',
                                     'thread = "warm:{slot}"\n[evt_health_overheat.fields]'))
    assert thread_problems(other), "событие другой нити — не открывающее"
    base = records["evt_health_overheat_cleared"].resolved()
    unthreaded = dataclasses.replace(records["evt_health_overheat_cleared"],
                                     _resolved={"": dataclasses.replace(base, thread=None)})
    assert thread_problems({**records, "evt_health_overheat_cleared": unthreaded}), "отбой без нити"


def test_the_once_guard_sees_a_key_without_owner_and_a_retired_key():
    registry = owners.load()
    plain = [k for k in registry.state if k.exact and re.fullmatch(r"[a-z][a-zA-Z0-9_]*", k.form)]
    owned = next(k.form for k in plain if not k.retired)
    retired = next(k.form for k in plain if k.retired)

    def one(key: str) -> dict[str, el.Record]:
        return el.parse(f'[evt_health_x]\nonce = "state:{key}"\n')

    assert not once_problems(one(owned), registry)
    assert once_problems(one("zz_planted_no_owner"), registry)
    assert once_problems(one(retired), registry)


def test_the_release_guard_sees_a_vanished_name_and_lets_a_renamed_one_go():
    records = el.parse('[evt_health_new_fact]\nrenamed_from = ["evt_health_old_fact"]\n')
    assert not released_problems(records, ["evt_health_new_fact", "evt_health_old_fact"])
    assert released_problems(records, ["evt_health_gone_fact"])
    assert released("# выпущенные\n\nevt_health_a\n  evt_health_b  \n") == ["evt_health_a", "evt_health_b"]


def test_the_ceiling_guard_reds_both_ways():
    records = el.parse('[evt_health_a]\n[evt_health_b]\naudience = ["admin"]\n')
    assert incomplete(records) == 1
    assert ceiling_problem(1, 1) is None
    assert ceiling_problem(2, 1) is not None and ceiling_problem(0, 1) is not None
