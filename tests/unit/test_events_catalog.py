"""Каталог имён событий и имена в местах выпуска уведомлений.

Имя события — константа каталога (`awgbot/proto/events.py`), вариант — из перечня
этого имени. Место выпуска называет событие именованным аргументом `kind` со
ссылкой на константу, а не строкой; число неназванных мест только убывает.

Цена ошибки: имя строкой с опечаткой — событие, которого нет в каталоге, уходит
в журнал и тесты как настоящее; вариант не из перечня — тест проводки сверяет
то, чего код не выпускает; новое уведомление без имени — по нему снова начнут
искать фразу.
"""
from __future__ import annotations

import ast
import re

import pytest

from awgbot.proto import events as ev
from tests.archkit import PKG, ROOT

pytestmark = pytest.mark.unit

KIND = re.compile(r"evt_[a-z][A-Za-z]*(_[a-z0-9]+)+")
VARIANT = re.compile(r"[a-z0-9_]+")
KIND_MAX = 48
# мест выпуска без имени события: только убывает; ноль — когда названы все
UNNAMED_MAX = 179


def _constants() -> dict[str, str]:
    return {name: value for name, value in vars(ev).items() if name.startswith("evt_")}


def _calls() -> list[tuple[str, int, ast.Call]]:
    out = []
    for path in sorted(PKG.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                called = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
                if called == "Notification":
                    out.append((str(path.relative_to(ROOT)), node.lineno, node))
    return out


def test_every_constant_is_its_own_name_and_is_in_the_catalog():
    consts = _constants()
    assert consts, "каталог пуст"
    assert all(name == value for name, value in consts.items())
    assert set(consts) == set(ev.CATALOG), "константы и каталог разошлись"


def test_names_and_variants_are_spelled_by_the_rule():
    for kind, variants in ev.CATALOG.items():
        assert KIND.fullmatch(kind) and len(kind) <= KIND_MAX, kind
        assert kind.split("_")[1] in ev.AREAS, f"{kind}: области нет в перечне"
        assert len(set(variants)) == len(variants), f"{kind}: вариант назван дважды"
        for variant in variants:
            assert VARIANT.fullmatch(variant), (kind, variant)


def test_the_pair_check_tells_a_missing_name_from_a_missing_variant():
    kind = next(k for k, v in ev.CATALOG.items() if v)
    assert ev.problem(kind) is None and ev.problem(kind, ev.CATALOG[kind][0]) is None
    assert ev.problem(kind, "no_such_variant") == "variant"
    assert ev.problem("evt_health_no_such_fact") == "kind"
    assert ev.name(kind, ev.CATALOG[kind][0]) == f"{kind}.{ev.CATALOG[kind][0]}" and ev.name(kind) == kind


def test_a_place_names_its_event_by_a_constant_of_the_catalog():
    bad = []
    for path, line, call in _calls():
        for kw in call.keywords:
            if kw.arg == "kind":
                value = kw.value
                named = (isinstance(value, ast.Attribute) and value.attr in ev.CATALOG) or \
                        (isinstance(value, ast.Name) and (value.id in ev.CATALOG or value.id == "kind"))
                if not named:
                    bad.append(f"{path}:{line}: имя события — не константа каталога")
            if kw.arg == "variant" and isinstance(kw.value, ast.Constant):
                kinds = [k.value.attr for k in call.keywords
                         if k.arg == "kind" and isinstance(k.value, ast.Attribute)]
                if kinds and ev.problem(kinds[0], str(kw.value.value)) is not None:
                    bad.append(f"{path}:{line}: у {kinds[0]} нет варианта {kw.value.value!r}")
    assert not bad, "\n".join(bad)


def test_the_number_of_unnamed_places_only_goes_down():
    unnamed = [f"{path}:{line}" for path, line, call in _calls() if not any(kw.arg == "kind" for kw in call.keywords)]
    assert len(unnamed) <= UNNAMED_MAX, (
        f"мест выпуска без имени события стало {len(unnamed)} (потолок {UNNAMED_MAX}): новое уведомление "
        "называет своё событие аргументом kind")
    assert len(unnamed) == UNNAMED_MAX, (
        f"названо ещё {UNNAMED_MAX - len(unnamed)} — опусти потолок UNNAMED_MAX до {len(unnamed)}")


def test_the_helper_refuses_a_note_without_a_name_and_a_pair_out_of_the_catalog():
    from awgbot.domain.services.types import Notification
    from tests import eventkit
    kind = next(k for k, v in ev.CATALOG.items() if v)
    good = Notification(7, "x", kind=kind, variant=ev.CATALOG[kind][0])
    assert eventkit.events([good]) == [(kind, ev.CATALOG[kind][0], 7)]
    assert eventkit.names([("notify", [good])]) == [ev.name(kind, ev.CATALOG[kind][0])]
    assert eventkit.to([good], kind) == [7] and eventkit.of([good], kind, "no_such_variant") == []
    with pytest.raises(AssertionError):
        eventkit.events([Notification(7, "x")])
    with pytest.raises(AssertionError):
        eventkit.events([Notification(7, "x", kind=kind, variant="no_such_variant")])
