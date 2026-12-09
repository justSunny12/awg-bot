"""Неизвестный исход транзакции env + link (`retry` с кодом `unknown`) — серверу кодом провода с `retry`, без события.

Цена ошибки: неизвестный исход, отвеченный отказом без `retry`, — сервер не повторит документ, а на шлюзе, может
быть, уже стоят новые строки; рассказанный человеку — тревога о том, что, возможно, встало.
"""
from __future__ import annotations

from awgbot.agent.gw.host.model import Applied
from awgbot.agent.wire.gwchan import doc

from ._make import document, link_conf

ENDPOINT = "vpn2.example.org" + ":51821"


def test_an_unknown_outcome_asks_the_server_to_repeat_with_the_unknown_code(rig):
    rig.scene.applied = Applied(state="retry", changed=(), how=None, why="unknown", detail="DUMMY")
    ack = rig.send(document(link=doc.LinkConf(conf=link_conf(ENDPOINT))))
    assert ack is not None and ack.retry is True, ack
    assert list(ack.failed) == ["env"] and ack.failed["env"].c == "unknown", ack.failed
    assert "env" not in ack.applied
    assert rig.events.kinds() == [], "неизвестный исход рассказан человеку"
