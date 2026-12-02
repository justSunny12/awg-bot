"""Документ сервера до полной обвязки сопряжения: фазы `pairing`, `accepted`, `keyed` — ответ «занято сопряжением» с
`retry`, хост не читается и не трогается, памятка документа не пишется.

Цена ошибки: документ, пришедший между фиксацией ключей и обвязкой, пишет в юнит, которого ещё нет, — окончательный
отказ без `retry`, сервер больше не шлёт, сопряжение не доходит до конца; хост, прочитанный до обвязки, — минуты
ожидания в потоке сессии.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.cfg.reply import reason
from awgbot.agent.gw.host.model import Applied
from awgbot.agent.wire.gwchan import doc

from ._make import ADMIN, document, mail


@pytest.mark.parametrize("phase", ["pairing", "accepted", "keyed"])
def test_a_document_before_the_plumbing_is_busy_with_retry_and_touches_no_host(rig, phase):
    rig.scene.phase = phase
    d = document(gen=5, server=doc.ServerSec(name="srv-one"), mail=mail(), admin=ADMIN)
    ack = rig.send(d)
    assert ack is not None and ack.retry is True, ack
    assert dict(ack.failed) == {"env": reason("busy", k="join")}, ack.failed
    assert (ack.gen, ack.hash, tuple(ack.applied)) == (d.gen, d.hash, ()), ack
    assert rig.scene.gwhost.calls == [], f"хост прочитан до обвязки: {[c.op for c in rig.scene.gwhost.calls]}"
    assert rig.scene.writes() == [] and rig.scene.calls("join.doc_applied") == []
    got = rig.api.document()
    assert got is None or (got.gen, got.digest) != (d.gen, d.hash), "памятка документа написана до обвязки"
    assert rig.events.kinds() == []


def test_an_unreadable_phase_is_not_taken_for_permission(rig):
    """Фазу сопряжения не узнать — «не узнать», а не «можно»: тот же ответ с `retry`, хост не тронут."""
    rig.scene.join.reset("phase")
    rig.scene.join.refuse("phase", "busy", {"why": "DUMMY"})
    ack = rig.send(document(gen=6))
    assert ack is not None and ack.retry is True and set(ack.failed) == {"*"}, ack
    assert rig.scene.gwhost.calls == []


@pytest.mark.parametrize("phase", ["linked", "done", None])
def test_after_the_plumbing_the_document_is_applied(rig, phase):
    rig.scene.phase = phase
    rig.scene.applied = Applied(state="ok", changed=("CLIENT_SUBNET",), how="restarted")
    ack = rig.send(document(gen=7))
    assert ack is not None and not ack.failed and "env" in ack.applied, ack
