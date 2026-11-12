"""Ядро агента: выпуск событий — договор и заглушка.

Цена ошибки: модуль зовёт `emit` не той формой — при приходе настоящего
выпуска все места вызова переписываются; событие с опечаткой в имени уходит
молча — проводка теряется без следа; значения полей в журнале процесса —
имена и адреса пользователей в журнале хоста; заглушка с таблицей или
доставкой — вторая очередь событий рядом с будущей.
"""
from __future__ import annotations

import ast
import inspect
import logging
import threading
from pathlib import Path

import pytest

from awgbot.agent.kernel.events import Emitted, Emitter, LogEmitter, shape_problem

pytestmark = pytest.mark.unit

LOGGER = "awgbot.kernel.events"


def test_the_contract_is_kind_variant_and_fields():
    for cls in (Emitter, LogEmitter):
        params = list(inspect.signature(cls.emit).parameters.values())
        assert [p.name for p in params] == ["self", "kind", "variant", "fields", "to", "quiet", "actions"]
        assert [p.default for p in params[2:]] == ["", None, None, False, None]
        assert [p.kind for p in params[4:]] == [inspect.Parameter.KEYWORD_ONLY] * 3


def test_the_stub_fits_the_contract():
    def emit_through(out: Emitter) -> None:
        out.emit("evt_service_restarted")
    stub = LogEmitter()
    emit_through(stub)
    assert stub.counts() == {"evt_service_restarted": 1}


def test_an_event_is_counted_under_kind_and_variant():
    stub = LogEmitter(strict=True)
    stub.emit("evt_gateway_restore_failed", "github_down", {"slot": 2})
    stub.emit("evt_gateway_restore_failed", "github_down", {"slot": 3})
    stub.emit("evt_gateway_restore_failed", "no_space")
    stub.emit("evt_subscription_expires_soon")
    assert stub.counts() == {"evt_gateway_restore_failed.github_down": 2, "evt_gateway_restore_failed.no_space": 1,
                             "evt_subscription_expires_soon": 1}
    assert stub.seen[0] == Emitted("evt_gateway_restore_failed", "github_down", {"slot": 2})
    assert [e.name for e in stub.seen][-1] == "evt_subscription_expires_soon"
    assert stub.rejected == ()


def test_the_fields_are_copied_at_the_moment_of_emission():
    stub = LogEmitter()
    fields = {"removed": 5}
    stub.emit("evt_service_action_log_trimmed", "", fields)
    fields["removed"] = 99
    assert dict(stub.seen[0].fields) == {"removed": 5}


def test_the_process_journal_gets_the_name_and_field_names_but_no_values(caplog):
    stub = LogEmitter()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        stub.emit("evt_users_profile_created", "by_admin", {"name": "Иван Петров", "address": "10.8.0.7"})
    assert "evt_users_profile_created.by_admin" in caplog.text
    assert "address, name" in caplog.text
    assert "Иван" not in caplog.text and "10.8.0.7" not in caplog.text


@pytest.mark.parametrize("kind, variant, fields, what", [
    ("service_restarted", "", {}, "имя"),                       # без evt_
    ("evt_service", "", {}, "имя"),                             # нет объекта и факта
    ("evt_Service_restarted", "", {}, "имя"),
    ("evt_service_Restarted", "", {}, "имя"),
    ("evt_service-restarted", "", {}, "имя"),
    ("evt_service_" + "x" * 40, "", {}, "имя"),                 # длиннее 48
    ("evt_service_restarted", "GitHub", {}, "вариант"),
    ("evt_service_restarted", "a.b", {}, "вариант"),
    ("evt_service_restarted", "", {"Slot": 1}, "поля"),
    ("evt_service_restarted", "", {"1st": 1}, "поля"),
])
def test_a_misspelt_event_is_named(kind, variant, fields, what):
    assert shape_problem(kind, variant, fields) == what


@pytest.mark.parametrize("kind, variant", [
    ("evt_service_restarted", ""), ("evt_gateway_restore_failed", "github_down"),
    ("evt_reservePair_link_down", "x2"), ("evt_service_action_log_trimmed", ""),
])
def test_a_well_spelt_event_passes(kind, variant):
    assert shape_problem(kind, variant, {"removed": 1, "since_at": "x"}) is None


def test_in_work_a_misspelt_event_is_not_lost_silently_and_does_not_break_the_caller(caplog):
    stub = LogEmitter()
    with caplog.at_level(logging.ERROR, logger=LOGGER):
        stub.emit("evt_service", "", {"x": 1})
    assert "не по форме" in caplog.text and "evt_service" in caplog.text
    assert stub.seen == () and stub.counts() == {}
    assert stub.rejected == (Emitted("evt_service", "", {"x": 1}),)


def test_in_tests_a_misspelt_event_fails_at_the_place_of_emission():
    stub = LogEmitter(strict=True)
    with pytest.raises(ValueError, match="evt_service"):
        stub.emit("evt_service")
    assert stub.seen == () and stub.rejected == ()


def test_clear_forgets_everything():
    stub = LogEmitter()
    stub.emit("evt_service_restarted")
    stub.emit("bad")
    stub.clear()
    assert stub.seen == () and stub.rejected == () and stub.counts() == {}


def test_threads_emit_without_losing_a_count():
    stub = LogEmitter()
    gate = threading.Barrier(4)

    def burst() -> None:
        gate.wait(10)
        for _ in range(250):
            stub.emit("evt_service_restarted")
    threads = [threading.Thread(target=burst) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert stub.counts() == {"evt_service_restarted": 1000}


def test_the_stub_has_neither_tables_nor_delivery():
    """Выпуск без очереди — журнал и счёт: ни базы, ни сети, ни очереди, ни соседей по ядру
    (кроме описания адресата)."""
    from awgbot.agent.kernel.events import log as stub_module
    tree = ast.parse(Path(stub_module.__file__).read_text(encoding="utf-8"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported <= {"__future__", "logging", "re", "threading", "collections", "dataclasses", "typing", "items"}
    text = Path(stub_module.__file__).read_text(encoding="utf-8").lower()
    assert "create table" not in text and "insert into" not in text
