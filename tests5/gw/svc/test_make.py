"""Самопроверка обвязки стенда `gw.svc`: обзор и помощник отвечают по договорам `core.*`, слова — словарём.

Цена ошибки: обвязка пропускает запись соседа не по словарю или теряет вызов помощника — тесты чистки проверяют
подставку, а не модуль.
"""
from __future__ import annotations

from awgbot.core.dns import api as dns_api
from awgbot.core.dns.model import SmbService
from awgbot.core.lan import api as lan_api

from ._make import JOB, NAS, PEER_NET, Scene, peer_svc, record


def test_the_browse_answers_what_the_scene_holds():
    scene = Scene()
    scene.found = (NAS,)
    assert scene.host.of("dns", dns_api.Api).mdns_browse("_smb._tcp") == (NAS,)


def test_services_put_is_journaled():
    scene = Scene()
    svc = SmbService(name="Media", host="media", addr="192.168.60.10", port=445)    # type: ignore[arg-type]
    assert scene.host.of("lan", lan_api.Api).services_put((svc,), (PEER_NET,)).job == JOB
    assert scene.puts() == [((svc,), (PEER_NET,))]


def test_the_peer_word_passes_the_dictionary():
    body = peer_svc(record("192.168.60.10"))
    assert body["items"] == [{"t": "_smb._tcp", "n": "Media", "h": "media", "p": 445, "a": "192.168.60.10"}]
