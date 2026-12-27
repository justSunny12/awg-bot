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
from dataclasses import replace

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import reasons
from awgbot.agent.wire.gwchan.link import feeds_hash
from awgbot.core.lan.model import FEED_MAX
from awgbot.proto.errors import HostRefusal
from tests5.kit import FakeClock

from ._make import DOMAINS, NETS, Scene, handler, lan_stand, lists_word, server_word, zblob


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


def test_a_feed_that_could_not_be_written_says_write_and_the_own_task_takes_over(tmp_path):
    """Не легли фиды — сервер получает `write`, а такт не считает их привезёнными и качает сам (как в 4.2.0: просить
    сервер повторить фиды шлюзу нечем)."""
    clock = FakeClock()
    scene = Scene(clock)
    scene.refuse("lan.feed_put", "failed", "write")
    st, scene, part = lan_stand(tmp_path, scene)
    handler(part, "lists")(lists_word())
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is False and _why(dict(ack)) == "write"
    assert part.hello().get("lists_hash") == "", "неприменённые фиды названы применёнными"
    st.tick("gw.lan.lists")
    assert scene.lists_runs == [False], "фиды не легли — а такт молчит, будто их возит канал"


def test_no_space_for_the_feeds_is_said_as_no_space(tmp_path):
    """Фиды не легли — нет места: серверу `write` с поломкой `no_space` (слово системы, не «ввод-вывод»)."""
    scene = Scene(FakeClock())
    scene.fail["lan.feed_put"] = HostRefused(HostRefusal(op="lan.feed_put", code="failed", why="write",
                                                         detail="ENOSPC"))
    st, scene, part = lan_stand(tmp_path, scene)
    handler(part, "lists")(lists_word())
    (ack,) = scene.said("lists_ack")
    why = reasons.parse_reason("lists", dict(ack).get("why"))
    assert (why.c, why.k) == ("write", "no_space")


def test_an_applied_delivery_after_a_broken_one_silences_the_own_task(tmp_path):
    clock = FakeClock()
    scene = Scene(clock)
    scene.refuse("lan.feed_put", "failed", "write")
    st, scene, part = lan_stand(tmp_path, scene)
    handler(part, "lists")(lists_word())
    scene.allow("lan.feed_put")
    handler(part, "lists")(lists_word())
    assert [a["ok"] for a in scene.said("lists_ack")] == [False, True]
    runs = len(scene.lists_runs)
    st.tick("gw.lan.lists")
    assert scene.lists_runs[runs:] == [], "фиды легли со второй доставки — а такт всё равно пошёл наружу"


def test_feeds_in_parts_are_one_packed_blob_cut_in_order(tmp_path):
    """`lists_part`: `z` частей — куски одной сжатой строки по порядку; целое ложится, когда пришли все, в любом
    порядке прихода."""
    st, scene, part = lan_stand(tmp_path)
    z = zblob()
    cut = [z[: len(z) // 2], z[len(z) // 2:]]
    digest = feeds_hash(DOMAINS, NETS)
    on = handler(part, "lists_part")
    on(server_word("lists_part", {"hash": digest, "i": 1, "n": 2, "z": cut[1]}))
    assert scene.feeds == {} and scene.said("lists_ack") == [], "половина фидов легла"
    on(server_word("lists_part", {"hash": digest, "i": 0, "n": 2, "z": cut[0]}))
    assert scene.feeds == {"domains.lst": DOMAINS.encode(), "nets.lst": NETS.encode()}
    (ack,) = scene.said("lists_ack")
    assert (ack["hash"], ack["ok"]) == (digest, True)


def test_parts_of_another_fingerprint_restart_the_assembly(tmp_path):
    st, scene, part = lan_stand(tmp_path)
    z = zblob()
    digest = feeds_hash(DOMAINS, NETS)
    on = handler(part, "lists_part")
    on(server_word("lists_part", {"hash": "ab" * 32, "i": 0, "n": 2, "z": z[: len(z) // 2]}))
    on(server_word("lists_part", {"hash": digest, "i": 1, "n": 2, "z": z[len(z) // 2:]}))
    assert scene.feeds == {}, "части разных фидов склеены в одно"
    on(server_word("lists_part", {"hash": digest, "i": 0, "n": 2, "z": z[: len(z) // 2]}))
    assert scene.feeds == {"domains.lst": DOMAINS.encode(), "nets.lst": NETS.encode()}


def test_a_packed_feed_over_the_ceiling_is_refused_before_unpacking(tmp_path, monkeypatch):
    """Потолок до распаковки — длина сжатой строки (тот же предел, что после): сверх него не распаковывается."""
    from awgbot.agent.gw.lan import feeds as lan_feeds
    monkeypatch.setattr(lan_feeds, "FEED_MAX", 64)
    st, scene, part = lan_stand(tmp_path)
    z = base64.b64encode(zlib.compress(json.dumps({"domains": DOMAINS * 20, "nets": NETS}).encode())).decode()
    assert len(z) > 64
    handler(part, "lists")(server_word("lists", {"hash": feeds_hash(DOMAINS * 20, NETS), "z": z}))
    assert scene.feeds == {}
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is False and _why(dict(ack)) == "damaged"


def test_lists_ok_alone_is_not_an_applied_feed(tmp_path):
    """`lists_ok` — подтверждение того, что уже применено; без применённых фидов оно не заставляет такт молчать."""
    st, scene, part = lan_stand(tmp_path)
    handler(part, "lists_ok")(server_word("lists_ok", {"hash": feeds_hash(DOMAINS, NETS)}))
    st.tick("gw.lan.lists")
    assert scene.lists_runs == [False], "одно подтверждение без фидов заглушило свою задачу"


def test_the_part_names_itself_and_its_words(tmp_path):
    _, _, part = lan_stand(tmp_path)
    assert part.name() == "gw.lan"
    assert {"lists", "lists_part", "lists_ok"} <= set(part.words())
    assert part.port() is None


# ── помощника списков нет ────────────────────────────────────────────────────

# отказ службы хоста на обновление без помощника — как его даёт `core.lan` (`unavailable{why: script}`, без текста)
NO_SCRIPT = HostRefused(HostRefusal(op="lan.lists_refresh", code="unavailable", why="script"))

def _no_helper_scene(clock: FakeClock) -> Scene:
    """Помощника на диске нет: `lists_state` говорит об этом, обновление списков служба хоста отвергает до задания."""
    scene = Scene(clock)
    scene.lists_state = replace(scene.lists_state, lists_helper=False)
    scene.fail["lan.lists_refresh"] = NO_SCRIPT
    return scene


def test_no_lists_helper_puts_no_feeds_and_answers_as_the_refused_refresh(tmp_path):
    """Помощника нет — фиды не кладутся (применять их нечем); ответ серверу — тот же отказ службы хоста `script`,
    что дало бы обновление без помощника."""
    st, scene, part = lan_stand(tmp_path, _no_helper_scene(FakeClock()))
    handler(part, "lists")(lists_word())
    assert scene.feeds == {} and "lan.feed_put" not in scene.ops(), "фиды легли на диск без помощника"
    assert "lan.lists_refresh" not in scene.ops()
    (ack,) = scene.said("lists_ack")
    why = reasons.parse_reason("lists", ack.get("why"))
    assert ack["ok"] is False and (why.c, why.k) == ("host", "script"), why
    assert part.hello().get("lists_hash") == ""


def test_the_answer_without_a_helper_is_the_one_the_refused_refresh_gave(tmp_path):
    """Тот же ответ, что прежде давал путь «фиды легли — обновление отвергнуто»: итог списков говорит «помощник
    есть», а служба хоста обновление отвергает."""
    clock = FakeClock()
    scene = Scene(clock)
    scene.fail["lan.lists_refresh"] = NO_SCRIPT
    st, scene, part = lan_stand(tmp_path, scene)
    handler(part, "lists")(lists_word())
    (old,) = scene.said("lists_ack")
    st2, scene2, part2 = lan_stand(tmp_path / "second", _no_helper_scene(FakeClock()))
    handler(part2, "lists")(lists_word())
    (new,) = scene2.said("lists_ack")
    assert dict(new) == dict(old)


def test_an_unread_lists_state_keeps_the_old_path(tmp_path):
    """«Не узнать ≠ нет»: итог списков не прочитан — фиды кладутся как прежде, решает отказ самого обновления."""
    clock = FakeClock()
    scene = Scene(clock)
    scene.refuse("lan.lists_state", "unavailable", "connect")
    st, scene, part = lan_stand(tmp_path, scene)
    handler(part, "lists")(lists_word())
    assert scene.feeds == {"domains.lst": DOMAINS.encode(), "nets.lst": NETS.encode()}
    (ack,) = scene.said("lists_ack")
    assert ack["ok"] is True


def _no_feed(scene: Scene) -> None:
    scene.lists_state = replace(scene.lists_state, domains=0)


def test_feeds_erased_with_the_transit_are_not_held_and_the_same_ones_are_applied_again(tmp_path):
    """Транзит выключили и включили: фида на диске нет, а запись о доставке цела. Назови шлюз прежний отпечаток —
    сервер ответил бы «у тебя уже это», и сайты шли бы мимо туннеля до смены фидов."""
    st, scene, part = lan_stand(tmp_path)
    handler(part, "lists")(lists_word())
    _no_feed(scene)
    assert part.hello().get("lists_hash") == ""
    handler(part, "lists")(lists_word())
    assert scene.lists_runs == [True, True], "те же фиды не применены, хотя на диске их нет"
    assert scene.said("lists_ack")[-1]["ok"] is True


def test_an_unread_state_of_the_lists_keeps_the_known_print(tmp_path):
    st, scene, part = lan_stand(tmp_path)
    handler(part, "lists")(lists_word())
    scene.refuse("lan.lists_state")
    assert part.hello().get("lists_hash") == feeds_hash(DOMAINS, NETS), "«не узнать» — не «фида нет»"


def test_the_own_job_works_while_the_brought_feeds_did_not_stand(tmp_path):
    """Сервер то же за сессию второй раз не шлёт: не встало из-за службы хоста — обновляет своя задача, один раз."""
    st, scene, part = lan_stand(tmp_path)
    handler(part, "lists")(lists_word())
    st.tick("gw.lan.lists")
    assert scene.lists_runs == [True], "опора: фиды возит канал — своя задача молчит"
    scene.lists_end = ("failed", None)
    handler(part, "lists")(lists_word("ipset=/other.example.org/vpn_domains\n"))
    scene.lists_end = ("ok", None)
    st.tick("gw.lan.lists")
    assert scene.lists_runs == [True, True, False], "привезённое не встало, а своя задача молчит"
    st.tick("gw.lan.lists")
    assert len(scene.lists_runs) == 3, "после своего обновления задача не замолчала"


def test_without_the_helper_the_own_job_is_not_woken(tmp_path):
    st, scene, part = lan_stand(tmp_path)
    handler(part, "lists")(lists_word())
    scene.lists_state = replace(scene.lists_state, lists_helper=False)
    handler(part, "lists")(lists_word("ipset=/other.example.org/vpn_domains\n"))
    st.tick("gw.lan.lists")
    assert scene.lists_runs == [True], "помощника нет — и своей задаче обновлять нечем"
