"""Самопроверка обвязки стенда `gw.lan`: подставной хост читает фид из дескриптора, слова собираются словарём.

Цена ошибки: обвязка «видит» фид, которого модуль не передал, или пропускает слово не по словарю — тесты фидов
проверяют подставку, а не модуль.
"""
from __future__ import annotations

import os
import tempfile

from awgbot.agent.wire.gwchan.link import feeds_hash
from awgbot.core.lan import api as lan_api
from tests5.kit import FakeClock

from ._make import DOMAINS, NETS, Scene, lists_word


def test_a_feed_is_read_from_the_descriptor_from_its_start():
    scene = Scene(FakeClock())
    with tempfile.TemporaryFile() as f:
        f.write(b"a.example.org\n")
        f.flush()
        os.lseek(f.fileno(), 3, os.SEEK_SET)
        scene.host.of("lan", lan_api.Api).feed_put("domains.lst", f.fileno())
    assert scene.feeds["domains.lst"] == b"a.example.org\n"


def test_the_lists_word_passes_the_dictionary_with_its_fingerprint():
    body = lists_word()
    assert body["hash"] == feeds_hash(DOMAINS, NETS)


def test_said_reads_words_of_both_paths():
    scene = Scene(FakeClock())
    scene.channel.send("lists_ack", {"hash": "ab" * 32, "ok": True})
    scene.channel.queue("lists_ack", {"hash": "cd" * 32, "ok": False})
    assert [b["ok"] for b in scene.said("lists_ack")] == [True, False]
