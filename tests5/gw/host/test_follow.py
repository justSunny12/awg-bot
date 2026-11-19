"""Перерезолв аплинка (`uplink_follow` и такт `gw.host.follow`): живой аплинк DNS не трогает, адрес Endpoint не
трогается, новый адрес — в ядро без перезапуска, прикол записью сильнее кэша резолвера на срок записи.

Цена ошибки: запрос DNS каждую минуту при живом аплинке — маячок; `awg set` при том же адресе — потеря пакетов каждую
минуту; перерезолв, когда Endpoint — адрес, — запись в никуда; аплинк, не переставленный после переезда сервера, —
шлюз без Telegram до перезапуска; адрес, поставленный по авторитетной записи и откаченный кэшем (до 300 с), — аплинк
снова на мёртвом адресе; прикол только в памяти — перезапуск агента в окно записи снимает его.
"""
from __future__ import annotations

from ._make import (MOVED_IP, NAME, SRV_IP, UPLINK_IF, UPLINK_SRV, UPLINK_TEXT, Scene, host_stand, restart,
                    uplink_text)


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
    """В роли сеть имён — `common.dnsauth.Names()`: тот же шов, что у стенда (резолв и запись у авторитетного)."""
    from awgbot.common import dnsauth
    scene = _stale()
    net = _Net()
    scene.dns = dnsauth.Names(net)            # type: ignore[assignment]
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow()) == ("set", "")
    assert net.asked == [NAME] and scene.peer_sets == [(UPLINK_IF, UPLINK_SRV, f"{MOVED_IP}:51820")]
    assert _state(st.api.uplink_follow(NAME, MOVED_IP)) == ("skip", "unresolved"), "запись не прочитана — не «нет»"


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


def test_a_never_answering_peer_is_also_checked(tmp_path):
    scene = Scene()
    scene.uplink_age(None)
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


# ── прикол адреса по авторитетной записи ─────────────────────────────────────
def _moved(tmp_path, ttl: int = 300):
    """Переезд: запись у авторитетного сервера уже на новом адресе, кэш резолвера ещё отдаёт прежний."""
    scene = _stale()
    scene.dns.auth[NAME] = ((MOVED_IP,), ttl)
    st, _ = host_stand(tmp_path, scene)
    return st, scene


def test_the_address_set_by_the_record_is_not_reverted_by_the_stale_cache(tmp_path):
    st, scene = _moved(tmp_path)
    assert _state(st.api.uplink_follow(NAME, MOVED_IP)) == ("set", "")
    assert scene.peer_sets[-1][2] == f"{MOVED_IP}:51820"
    st.clock.shift(seconds=120)
    scene.uplink_age(600)                                   # рукопожатие с новым адресом ещё не освежилось
    st.api.uplink_follow()
    assert len(scene.peer_sets) == 1 and scene.uplink_live == MOVED_IP, "кэш резолвера перебил прикол"


def test_the_pin_ends_with_the_record_term(tmp_path):
    st, scene = _moved(tmp_path, ttl=300)
    st.api.uplink_follow(NAME, MOVED_IP)
    st.clock.shift(seconds=3600)
    scene.uplink_age(600)
    assert _state(st.api.uplink_follow()) == ("set", ""), "прикол пережил срок записи"
    assert scene.uplink_live == SRV_IP


def test_a_record_without_the_expected_address_sets_nothing_and_pins_nothing(tmp_path):
    scene = _stale()
    scene.dns.auth[NAME] = (("198.51.100.7",), 300)
    st, _ = host_stand(tmp_path, scene)
    assert _state(st.api.uplink_follow(NAME, MOVED_IP)) == ("skip", "not_expected")
    assert scene.peer_sets == []
    scene.dns.cache[NAME] = (MOVED_IP,)
    assert _state(st.api.uplink_follow()) == ("set", ""), "прикол без постановки по записи"


def test_the_pin_survives_an_agent_restart_within_the_record_term(tmp_path):
    st, scene = _moved(tmp_path)
    st.api.uplink_follow(NAME, MOVED_IP)
    st.clock.shift(seconds=60)
    scene.uplink_age(600)
    st2 = restart(st, scene)
    st2.start()
    st2.api.uplink_follow()
    assert len(scene.peer_sets) == 1 and scene.uplink_live == MOVED_IP, "перезапуск агента снял прикол"
