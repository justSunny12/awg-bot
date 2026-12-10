"""Вложенный отказ службы хоста в переезде несёт вид задания: разбор формы `unavailable{via: core}` — тем же
сужением, что перевод с провода.

Цена ошибки: отказ «занято заданием» внутри `failed{why: peer | script | resolver, host}` теряет вид, хотя у
отказа самой операции он есть, — одна форма отказа хоста в двух местах разная.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import api_error
from awgbot.agent.kernel.host.errors import host_part
from awgbot.agent.migration._state import host_of
from awgbot.proto.errors import ApiError, HostRefusal


def test_a_nested_busy_job_refusal_keeps_its_kind():
    inner = api_error(HostRefusal(op="iface.define", code="busy", why="job", kind="ifdefine"))
    got = host_of(inner)
    assert got is not None and got.kind == "ifdefine"
    assert host_part(got)["kind"] == "ifdefine"


@pytest.mark.parametrize("data", [
    {"code": "busy", "why": "job", "kind": "DUMMY"},
    {"code": "busy", "why": "job", "kind": ["ifdefine"]},
    {"code": "failed", "why": "exit", "kind": "ifdefine"},
])
def test_a_foreign_or_misplaced_kind_is_empty(data):
    got = host_of(ApiError("unavailable", {"via": "core", "op": "iface.define", **data}))
    assert got is not None and got.kind == "" and "kind" not in host_part(got)
