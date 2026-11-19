"""Фиды VPN-транзита, привезённые каналом: сверка отпечатка, потолок после распаковки, ответ серверу, поле `hello`.

Цена ошибки: повреждённый в пути или подменённый фид встаёт в резолвер шлюза — локальная сеть идёт не туда; сжатый
фид-бомба распаковывается в память агента без предела; сервер не узнаёт, что фиды не встали, и шлёт их снова
каждой сессией (или не шлёт вовсе); после перезапуска шлюз не называет отпечаток применённого, и сервер везёт те
же фиды заново.
"""
from __future__ import annotations

import base64
import json
import zlib

from awgbot.agent.wire.gwchan import reasons
from awgbot.agent.wire.gwchan.link import feeds_hash
from awgbot.core.lan.model import FEED_MAX
from tests5.kit import FakeClock

from ._make import DOMAINS, NETS, Scene, handler, lan_stand, lists_word, server_word


def _why(ack: dict) -> str:
    return reasons.parse_reason("lists", ack.get("why")).c


def test_feeds_with_a_matching_fingerprint_are_put_refreshed_from_the_feed_and_confirmed(tmp_path):
    st, scene, part = lan_stand(tmp_path)
    handler(part, "lists")(lists_word())
    assert scene.feeds == {"domains.lst": DOMAINS.encode(), "nets.lst": NETS.encode()}, \
        "служба хоста получила не те фиды"
    assert scene.lists_runs == [True], "списки не собраны из привезённых фидов (или пошли качать сами)"
    ops = scene.ops()
    assert max(i for i, op in enumerate(ops) if op == "lan.feed_put") < ops.index("lan.lists_refresh"), \
        "списки собраны раньше, чем легли фиды"
    (ack,) = scene.said("lists_ack")
    assert (ack["hash"], ack["ok"]) == (feeds_hash(DOMAINS, NETS), True)


def test_hello_names_the_fingerprint_of_the_applied_feeds(tmp_path):
    st, _, part = lan_stand(tmp_path)
    handler(part, "lists")(lists_word())
    assert part.hello().get("lists_hash") == feeds_hash(DOMAINS, NETS)


def test_a_wrong_fingerprint_puts_nothing_and_says_damaged(tmp_path):
    st, scene, part = lan_stand(tmp_path)
    handler(part, "lists")(lists_word(hash_="ab" * 32))
    assert scene.feeds == {} and scene.lists_runs == [], "фид с чужим отпечатком лёг в резолвер"
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is False and _why(dict(ack)) == "damaged"


def test_a_blob_that_is_not_zlib_puts_nothing_and_says_damaged(tmp_path):
    st, scene, part = lan_stand(tmp_path)
    junk = base64.b64encode(b"not zlib at all").decode()
    handler(part, "lists")(server_word("lists", {"hash": feeds_hash(DOMAINS, NETS), "z": junk}))
    assert scene.feeds == {}
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is False and _why(dict(ack)) == "damaged"


def test_a_feed_over_the_ceiling_after_unpacking_puts_nothing(tmp_path):
    """Сжатая строка укладывается в предел провода, а распакованная больше потолка фида — отказ, а не
    распаковка без предела."""
    st, scene, part = lan_stand(tmp_path)
    domains = "a" * (FEED_MAX + 1)
    z = base64.b64encode(zlib.compress(json.dumps({"domains": domains, "nets": NETS}).encode(), 9)).decode()
    handler(part, "lists")(server_word("lists", {"hash": feeds_hash(domains, NETS), "z": z}))
    assert scene.feeds == {}, "фид больше потолка лёг на диск"
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is False


def test_transit_off_takes_no_feeds_and_says_off(tmp_path):
    clock = FakeClock()
    st, scene, part = lan_stand(tmp_path, Scene(clock, lan_mode=False))
    handler(part, "lists")(lists_word())
    assert scene.feeds == {} and scene.lists_runs == []
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is False and _why(dict(ack)) == "off"


def test_a_feed_that_could_not_be_written_says_write_and_marks_the_delivery_broken(tmp_path):
    clock = FakeClock()
    scene = Scene(clock)
    scene.refuse("lan.feed_put", "failed", "write")
    st, scene, part = lan_stand(tmp_path, scene)
    handler(part, "lists")(lists_word())
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is False and _why(dict(ack)) == "write"
    notes = [c.args for c in scene.channel.calls if c.op == "retry_note"]
    assert notes and notes[-1]["delivery"] == "lists" and notes[-1]["broken"] != "", \
        "поломка доставки на шлюзе не отмечена — сервер не попросят повторить"


def test_an_applied_delivery_clears_the_broken_mark(tmp_path):
    st, scene, part = lan_stand(tmp_path)
    handler(part, "lists")(lists_word())
    notes = [c.args for c in scene.channel.calls if c.op == "retry_note" and c.args["delivery"] == "lists"]
    assert notes and notes[-1]["broken"] == "", "применённая доставка не сняла отметку поломки"


def test_the_part_names_itself_and_its_words(tmp_path):
    _, _, part = lan_stand(tmp_path)
    assert part.name() == "gw.lan"
    assert {"lists", "lists_part", "lists_ok"} <= set(part.words())
    assert part.port() is None
