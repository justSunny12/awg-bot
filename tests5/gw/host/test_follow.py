"""Перерезолв аплинка и линка (`uplink_follow` и такт `gw.host.follow`): живой интерфейс DNS не трогает,
числовой Endpoint не меняется, новый адрес имени — в ядро без перезапуска.

Цена ошибки: запрос DNS каждую минуту при живом аплинке — маячок; `awg set` при том же адресе — потеря пакетов каждую
минуту; перерезолв, когда Endpoint — адрес, — запись в никуда; аплинк, не переставленный после переезда сервера, —
шлюз без Telegram до перезапуска.
"""
from __future__ import annotations

import pytest

from ._make import (LINK_IF, LINK_MOVED, LINK_TEXT, MOVED_IP, NAME, NEW_PUB, SRV_IP, SRV_PUB, UPLINK_IF, UPLINK_SRV,
                    UPLINK_TEXT, Scene, host_stand, uplink_text)


def _stale(**kw) -> Scene:
    scene = Scene(**kw)
    scene.uplink_age(600)
    return scene


def _state(f) -> tuple[str, str]:
    return f.state, f.why


def test_a_fresh_uplink_does_not_even_resolve_the_name(tmp_path):
    st, scene = host_stand(tmp_path)
    assert _state(st.api.uplink_follow()) == ("fresh", "")
    assert scene.dns.lookups == [] and "net.socket" not in scene.ops(), "живой аплинк — запрос DNS каждую минуту"
    assert scene.peer_sets == []


def test_the_same_address_is_left_alone(tmp_path):
    st, scene = host_stand(tmp_path, _stale())
    assert _state(st.api.uplink_follow()) == ("same", "")
    assert scene.dns.lookups == [NAME] and scene.peer_sets == []
    assert "net.socket" not in scene.ops(), "имя Endpoint разрешает системный резолвер, своего сокета нет"


class _Net:
    """Сеть общего помощника имён (`common.dnsauth.Net`): системный резолвер знает новый адрес, запросов UDP нет."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def ask(self, server: str, packet: bytes, timeout: float) -> bytes:
        raise OSError("нет сети")

    def lookup(self, name: str, timeout: float) -> list[str]:
        self.asked.append(name)
        return [MOVED_IP] if name == NAME else []

    def resolvers(self) -> list[str]:
        return []


def test_the_role_names_helper_fits_the_net_seam_of_the_build(tmp_path):
    """В роли сеть имён — `common.dnsauth.Names()`: тот же шов, что у стенда."""
    from awgbot.common import dnsauth
    scene = _stale()
    net = _Net()
    scene.dns = dnsauth.Names(net)            # type: ignore[assignment]
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow()) == ("set", "")
    assert net.asked == [NAME] and scene.peer_sets == [(UPLINK_IF, UPLINK_SRV, f"{MOVED_IP}:51820")]



def test_a_moved_name_sets_the_new_endpoint_in_the_kernel_and_leaves_the_conf(tmp_path):
    scene = _stale()
    scene.dns.cache[NAME] = (MOVED_IP,)
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow()) == ("set", "")
    assert scene.peer_sets == [(UPLINK_IF, UPLINK_SRV, f"{MOVED_IP}:51820")]
    assert scene.uplink == UPLINK_TEXT
    assert not {"link.gw_uplink_begin", "link.gw_link_apply", "iface.restart"} & set(scene.ops()), \
        "перерезолв перезапускал аплинк или переписывал конфиг"
    assert _state(st.api.uplink_follow()) == ("same", ""), "второй проход после переезда снова ставит адрес"
    assert len(scene.peer_sets) == 1


@pytest.mark.parametrize("age", [None, -600], ids=["никогда", "из-будущего"])
def test_a_never_answering_peer_is_also_checked(tmp_path, age):
    """Рукопожатия не было или его момент позже часов (часы перевели назад) — свежесть не доказана, имя
    спрашивается заново."""
    scene = Scene()
    scene.uplink_age(age)
    scene.dns.cache[NAME] = (MOVED_IP,)
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow()) == ("set", "")


def test_an_address_endpoint_is_not_touched(tmp_path):
    scene = _stale()
    scene.uplink = uplink_text(f"{SRV_IP}:51820")
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow()) == ("skip", "ip")
    assert scene.dns.lookups == [] and scene.peer_sets == []


def test_without_an_uplink_there_is_nothing_to_do(tmp_path):
    scene = _stale()
    scene.uplink = None
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow()) == ("skip", "no_uplink")
    assert scene.peer_sets == []


def test_an_unresolvable_name_is_skipped_without_touching_the_link(tmp_path):
    scene = _stale()
    scene.dns.cache.clear()
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow()) == ("skip", "unresolved")
    assert scene.peer_sets == []


def test_a_refused_kernel_write_is_reported_not_raised(tmp_path):
    scene = _stale()
    scene.dns.cache[NAME] = (MOVED_IP,)
    scene.fail("iface.peer_endpoint_live")
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow()) == ("skip", "set_failed")


def test_the_tick_runs_the_same_reresolve(tmp_path):
    scene = _stale()
    scene.dns.cache[NAME] = (MOVED_IP,)
    st, _ = host_stand(tmp_path, scene)
    st.tick("gw.host.follow")
    assert scene.peer_sets == [(UPLINK_IF, UPLINK_SRV, f"{MOVED_IP}:51820")]
    assert st.events.kinds() == [], "перерезолв выпустил событие"



@pytest.mark.parametrize("age", [181, None, -600])     # -600 — рукопожатие «из будущего»: часы перевели назад
def test_tick_follows_a_moved_control_link_without_reconfiguring_it(tmp_path, age):
    scene = Scene(uplink=None, link_text=LINK_TEXT.replace(":51821", ":8443"))
    scene.link_age(age)
    scene.dns.cache[NAME] = (MOVED_IP,)
    st, _ = host_stand(tmp_path, scene)

    assert _state(st.api.uplink_follow()) == ("skip", "no_uplink")
    assert scene.dns.lookups == []
    st.tick("gw.host.follow")
    assert scene.peer_sets == [(LINK_IF, SRV_PUB, f"{MOVED_IP}:8443")]
    assert scene.link_text == LINK_TEXT.replace(":51821", ":8443")
    assert scene.writes() == ["iface.peer_endpoint_live"]
    assert st.events.kinds() == []
    st.tick("gw.host.follow")
    assert len(scene.peer_sets) == 1


@pytest.mark.parametrize("kind", ["fresh", "numeric", "absent", "unread_env", "unread_conf", "many", "other_key"])
def test_tick_only_resolves_a_stale_link_with_the_configured_peer(tmp_path, kind):
    scene = Scene(uplink=None)
    scene.link_age(180 if kind == "fresh" else 600)
    scene.dns.cache[NAME] = (MOVED_IP,)
    if kind == "numeric":
        scene.link_text = LINK_MOVED
    elif kind == "absent":
        scene.link_present = False
    elif kind == "unread_env":
        scene.fail("link.gw_env", times=2)
    elif kind == "unread_conf":
        scene.link_text = None
    elif kind == "many":
        scene.link_peers = 2
    elif kind == "other_key":
        scene.link_text = LINK_TEXT.replace(SRV_PUB, NEW_PUB)
    st, _ = host_stand(tmp_path, scene)
    st.tick("gw.host.follow")
    assert scene.dns.lookups == []
    assert scene.peer_sets == []


@pytest.mark.parametrize("answer", [(), (SRV_IP,), ("127.0.0.1",)])
def test_tick_skips_unusable_or_unchanged_control_link_dns_answer(tmp_path, answer):
    scene = Scene(uplink=None)
    scene.link_age(600)
    scene.dns.cache[NAME] = answer
    st, _ = host_stand(tmp_path, scene)
    st.tick("gw.host.follow")
    assert scene.dns.lookups == [NAME]
    assert scene.peer_sets == []


@pytest.mark.parametrize("changed", ["handshake", "port", "peer", "endpoint"])
def test_tick_rechecks_the_control_link_after_dns(tmp_path, monkeypatch, changed):
    scene = Scene(uplink=None)
    scene.link_age(600)
    scene.dns.cache[NAME] = (MOVED_IP,)
    resolve = scene.dns.resolve4

    def change_during_resolution(host, timeout):
        if changed == "handshake":
            scene.link_age(0)
        elif changed == "port":
            scene.link_text = LINK_TEXT.replace(":51821", ":8443")
        elif changed == "peer":
            scene.link_text = LINK_TEXT.replace(SRV_PUB, NEW_PUB)
        else:
            scene.link_live = "192.0.2.3:51821"
        return resolve(host, timeout)

    monkeypatch.setattr(scene.dns, "resolve4", change_during_resolution)
    st, _ = host_stand(tmp_path, scene)
    st.tick("gw.host.follow")
    assert scene.dns.lookups == [NAME]
    assert scene.peer_sets == []



def test_a_refused_control_link_write_can_be_retried_on_next_tick(tmp_path):
    scene = Scene(uplink=None)
    scene.link_age(600)
    scene.dns.cache[NAME] = (MOVED_IP,)
    scene.fail("iface.peer_endpoint_live")
    st, _ = host_stand(tmp_path, scene)
    st.tick("gw.host.follow")
    assert scene.peer_sets == []
    st.tick("gw.host.follow")
    assert scene.peer_sets == [(LINK_IF, SRV_PUB, f"{MOVED_IP}:51821")]


@pytest.mark.parametrize("when", ["before", "during_dns"])
def test_a_held_apply_lock_keeps_the_control_link_untouched(tmp_path, monkeypatch, when):
    """Применение документа держит замок — перерезолв линка не сверяет и не пишет: до DNS не спрашивает имя,
    замок взяли за время DNS — не пишет в ядро."""
    scene = Scene(uplink=None)
    scene.link_age(600)
    scene.dns.cache[NAME] = (MOVED_IP,)
    st, _ = host_stand(tmp_path, scene)
    lock = st.api._rs.lock
    if when == "before":
        assert lock.acquire(blocking=False)
    else:
        resolve = scene.dns.resolve4

        def taken_during_resolution(host, timeout):
            assert lock.acquire(blocking=False)
            return resolve(host, timeout)
        monkeypatch.setattr(scene.dns, "resolve4", taken_during_resolution)
    try:
        st.tick("gw.host.follow")
    finally:
        lock.release()
    assert scene.dns.lookups == ([] if when == "before" else [NAME])
    assert scene.peer_sets == []


def test_the_tick_reads_the_plumbing_environment_once(tmp_path):
    """Такт раз в минуту: окружение обвязки — одно чтение на аплинк и линк вместе."""
    st, scene = host_stand(tmp_path)
    before = scene.ops().count("link.gw_env")
    st.tick("gw.host.follow")
    assert scene.ops().count("link.gw_env") - before == 1, scene.ops()

