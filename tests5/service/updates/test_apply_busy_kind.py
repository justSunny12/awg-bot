"""Установка выпуска при идущем задании службы хоста: отказ агента называет вид задания.

Цена ошибки: `update.apply` отвечает «занято заданием» без вида — клиент не знает, какая работа держит установку.
"""
from __future__ import annotations

from tests5.kit import refused

from ._make import NEWER, VERSION, accept_apply, bare


def test_apply_during_a_host_job_answers_busy_with_its_kind(u):
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER, gen=3)
    u.st.tick("updates.check")
    [ref] = [r for r in u.api.releases() if bare(r.tag) == NEWER]
    accept_apply(u.p)
    u.p.host.reset("update.apply").refuse("update.apply", "busy", why="job", kind="routeprov")
    e = refused(u.api.apply, ref)
    assert e.name == "unavailable"
    assert {k: e.data.get(k) for k in ("via", "op", "code", "why", "kind")} == {
        "via": "core", "op": "update.apply", "code": "busy", "why": "job", "kind": "routeprov"}
