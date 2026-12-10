"""Вид идущего задания в отказе службы хоста: `busy{why: job, kind}` доходит до модуля и до клиента агента.

Цена ошибки: служба хоста называет, какое задание держит операцию (`kind`), а агент вид теряет — клиент получает
«занято заданием» без вида и не может сказать, чего ждать; чужое слово вида, пропущенное как есть, стало бы
текстом в коде решения.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.kernel.host import HostClient, HostRefused, api_error, refusal
from awgbot.agent.kernel.host.errors import host_part
from awgbot.core.job.model import JobKind
from awgbot.proto.errors import HostRefusal, RemoteError


@pytest.mark.parametrize("kind", get_args(JobKind))
def test_a_busy_job_refusal_keeps_the_kind_of_the_job(kind):
    r = refusal("update.apply", RemoteError("busy", {"why": "job", "kind": kind}, via="core"))
    assert r == HostRefusal(op="update.apply", code="busy", why="job", kind=kind), "вид задания потерян"
    assert api_error(r).data == {"via": "core", "op": "update.apply", "code": "busy", "why": "job", "detail": "",
                                 "kind": kind}, "ответ агента без вида задания"


@pytest.mark.parametrize("kind", ["DUMMY", "", 7, None, "routeprov " * 20, ["routeprov"], {"routeprov": 1}, [1], {}])
def test_a_foreign_kind_is_empty_not_text(kind):
    r = refusal("update.apply", RemoteError("busy", {"why": "job", "kind": kind}, via="core"))
    assert r.kind == "" and "kind" not in host_part(r), "вид не из перечня прошёл в отказ"


@pytest.mark.parametrize("name,data", [
    ("busy", {"why": "update", "kind": "routeprov"}),
    ("failed", {"why": "exit", "kind": "routeprov"}),
    ("internal", {"why": "job", "kind": "routeprov"}),
])
def test_the_kind_belongs_only_to_busy_by_a_job(name, data):
    assert refusal("update.apply", RemoteError(name, data, via="core")).kind == ""


def test_other_refusals_keep_their_form():
    r = refusal("iface.heads", RemoteError("failed", {"why": "read", "path": "/etc/awg/x.conf"}, via="core"))
    assert host_part(r) == {"op": "iface.heads", "code": "failed", "why": "read", "detail": "",
                            "path": "/etc/awg/x.conf"}
    bare = HostRefusal(op="iface.show", code="busy", why="job")
    assert api_error(bare).data == {"via": "core", "op": "iface.show", "code": "busy", "why": "job", "detail": ""}


def test_the_host_client_hands_the_kind_to_the_module():
    class Update:
        def apply(self) -> None:
            raise RemoteError("busy", {"why": "job", "kind": "sshdport"}, via="core")

    client = HostClient(lambda module, api, waiting: Update(), lambda: None)
    with pytest.raises(HostRefused) as got:
        client.of("update", Update).apply()
    assert (got.value.refusal.code, got.value.refusal.why, got.value.refusal.kind) == ("busy", "job", "sshdport")
