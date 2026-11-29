"""Эталоны восстановления из копии, снятые кодом 4.2.0: на месте, сняты с нынешнего описания и разбираются.

Эталоны не пересобираются здесь — их снимает сборщик корпуса на теге. Тест держит корпус пригодным для
сравнения: каждый сценарий описания имеет эталон с отпечатком этого описания, план эталона дал те же
линию и случаи слотов, проекция ссылается только на свои строки, перечень принятых отличий не пустеет
молча, сравнение замечает правку значения и отсутствующий путь.
"""
from __future__ import annotations

import copy as _copy
from fnmatch import fnmatchcase

import pytest

from tests5.fixtures.restore420 import corpus, scenarios

NAMES = corpus.names()


def test_every_scenario_has_a_golden_and_no_golden_is_left_without_a_scenario():
    have = {p.stem for p in corpus.GOLDEN.glob("*.json")}
    assert len(NAMES) == len(set(NAMES))
    assert have == set(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_the_golden_was_taken_from_this_very_description(name):
    g = corpus.load(name)
    sc = scenarios.by_name(name)
    assert (g["scenario"], g["now"]) == (name, scenarios.NOW)
    assert g["digest"] == scenarios.digest(sc), "описание правлено после снятия эталона — пересобрать корпус"


@pytest.mark.parametrize("name", NAMES)
def test_the_golden_plan_is_the_one_the_description_declares(name):
    p = corpus.projection(name)
    sc = scenarios.by_name(name)
    assert set(p) == set(corpus.PARTS)
    assert p["plan"]["line"] == sc.line
    assert sorted(tuple(c) for c in p["plan"]["cases"]) == list(sc.cases)
    assert (p["recheck"] is None) == (sc.line == "same")


@pytest.mark.parametrize("name", NAMES)
def test_the_projection_refers_only_to_its_own_rows(name):
    p = corpus.projection(name)
    made, devs = set(p["profiles"]), p["devices"]
    for d in devs.values():
        assert d["owner"] in made
        assert d["holder"] is None or d["holder"] in made
        assert d["twin"] is None or d["twin"] in devs
    for s in p["slots"].values():
        assert s["device"] in devs and devs[s["device"]]["gateway"]
    assert p["admin"] is None or p["admin"] in made
    for lost in p["lost"]:
        assert lost["profile"] in made and lost["pub"] not in devs
    assert not set(p["dead"]) & set(devs)
    assert p["blocked"] == sorted(d["address"] for d in devs.values() if d["block"])
    assert len({d["address"] for d in devs.values()}) == len(devs)


def test_every_line_meets_every_slot_case_it_can_have():
    seen = {(s.line, case) for s in scenarios.SCENARIOS for _, case in s.cases}
    by_files = {"same", "rekeyed", "removed"}               # база не читается: слоты — только по файлам линков
    every = {"same", "rekeyed", "device", "twin", "removed", "added"}
    for line in scenarios.LINES:
        want = by_files if line == "unreadable" else every | ({"restored"} if line != "same" else set())
        assert want <= {c for ln, c in seen if ln == line}, line
    readded = [s for s in scenarios.SCENARIOS if {c for n, c in s.cases if n == 1} == {"removed", "added"}]
    assert {s.line for s in readded} >= {"same", "clean", "foreign"}


def test_the_edge_cases_of_the_merge_are_in_the_corpus():
    p = {n: corpus.projection(n) for n in NAMES}
    assert any(x["lost"] for x in p.values()), "конфликт адреса"
    assert any(x["dead"] for x in p.values()), "мёртвое устройство слота копии"
    sc = {s.name: s for s in scenarios.SCENARIOS}
    assert any(s.copy.admin != s.admin_tg and s.line != "same" for s in sc.values()), "администратора нет в копии"
    assert any(s.live.admin is None for s in sc.values()), "администратора нет на живом"
    assert {bool(s.live.phrase) for s in sc.values() if s.line != "unreadable"} == {True, False}
    same_key = [s for s in sc.values() if s.line != "same"
                and {d.pub for d in s.copy.devices} & {sl.device for sl in s.live.slots} - {sl.device for sl in s.copy.slots}]
    assert same_key, "ключ нового устройства слота уже есть в копии"
    reused = [s for s in sc.values() if s.line == "same" and any(
        a.id == b.id and a.created_at != b.created_at for a in s.copy.profiles for b in s.live.profiles)]
    assert reused, "тот же номер профиля у другой строки"


@pytest.mark.parametrize("sc", scenarios.SCENARIOS, ids=lambda s: s.name)
def test_each_side_of_the_description_can_be_laid_into_a_base(sc):
    for side in (sc.copy, sc.live):
        if side.unreadable:                    # от нечитаемой базы остаются только файлы линков слотов
            assert not side.profiles and not side.devices
            continue
        ids = {p.id for p in side.profiles}
        assert len(ids) == len(side.profiles) and len({p.created_at for p in side.profiles}) == len(ids)
        assert len({d.pub for d in side.devices}) == len({d.address for d in side.devices}) == len(side.devices)
        pubs = {d.pub for d in side.devices}
        for d in side.devices:
            assert d.profile in ids and (d.holder is None or d.holder in ids) and (d.twin is None or d.twin in pubs)
        assert all(s.device in pubs for s in side.slots)
        assert side.admin is None or side.admin in {p.tg for p in side.profiles}


def test_each_accepted_difference_has_a_reason_and_still_covers_something():
    every = {path for n in NAMES for path in corpus.flat(corpus.projection(n))}
    for rule in corpus.ALLOWED:
        assert rule.reason.strip()
        covered = [n for n in NAMES if any(fnmatchcase(n, s) for s in rule.scenarios)]
        assert covered, rule
        paths = {path for n in covered for path in corpus.flat(corpus.projection(n))}
        assert any(fnmatchcase(path, pat) for path in paths for pat in rule.paths), rule
        # путь, которого нет ни в одном эталоне, ничего не прикрывает
        assert all(any(fnmatchcase(path, pat) for path in every) for pat in rule.paths), rule


def test_the_comparison_sees_a_changed_value_and_a_missing_path():
    name = "foreign_device"
    got = _copy.deepcopy(corpus.projection(name))
    assert corpus.diff(name, got, prefixes=corpus.PARTS) == []
    pub = next(iter(got["devices"]))
    got["devices"][pub]["name"] = "другое"
    del got["slots"]["1"]
    out = corpus.diff(name, got, prefixes=corpus.PARTS)
    assert any(f"devices/{pub}/name" in line for line in out)
    assert any("slots/1/" in line for line in out)
    assert corpus.diff(name, got, prefixes=("profiles", "state")) == [], "вне названных частей не сравнивается"


def test_an_accepted_difference_is_not_reported_and_only_where_accepted():
    same, other = "same_same", "foreign_same"
    for name in (same, other):
        got = _copy.deepcopy(corpus.projection(name))
        got["recheck"] = {"expired": 0, "traffic": 0}
        out = corpus.diff(name, got, prefixes=("recheck",))
        assert (out == []) == (name == same)
