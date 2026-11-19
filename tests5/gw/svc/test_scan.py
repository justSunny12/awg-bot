"""Обзор SMB своей сети (`scan`): гистерезис, «не узнать ≠ нет», отправка серверу, такт со сдвигом.

Цена ошибки: сервер в локальной сети на минуту ушёл в сон — и пропадает у соседей из Finder; обзор не удался —
и весь список своих серверов стирается у всех соседей; неизменный список уходит серверу каждые 15 минут
(трафик и маячок в туннеле); новый сервер сосед видит только после переподключения.
"""
from __future__ import annotations

from awgbot.agent.gw.svc.model import GONE_AFTER, SCAN_EVERY_S
from awgbot.agent.kernel.sched import Every

from ._make import NAS, Scene, server_now, svc_stand


def _names(body) -> list[str]:
    return [str(i["n"]) for i in body["items"]]                                     # type: ignore[index]


def test_the_scan_tick_is_jittered_by_forty_percent(tmp_path):
    st, _, _ = svc_stand(tmp_path)
    job = st.sched.jobs["gw.svc.scan"]
    when = job.when() if callable(job.when) else job.when
    assert when == Every(SCAN_EVERY_S)
    assert job.jitter == SCAN_EVERY_S * 40 // 100, "строго периодический обзор — маячок"


def test_state_is_none_before_the_first_tick(tmp_path):
    st, _, _ = svc_stand(tmp_path)
    assert st.api.state() is None


def test_a_new_server_appears_at_once_and_goes_to_the_server(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    scene.found = (NAS,)
    assert st.api.scan() is True
    smb = st.api.state()
    assert smb is not None and smb.own == ("NAS",) and smb.active is True
    (body,) = scene.said("svc")
    assert _names(body) == ["NAS"] and body["items"][0]["a"] == NAS.addr                # type: ignore[index]


def test_an_unchanged_list_is_not_sent_again(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    scene.found = (NAS,)
    st.api.scan()
    assert st.api.scan() is False
    assert len(scene.said("svc")) == 1, "неизменный список ушёл серверу второй раз"


def test_a_vanished_server_goes_away_only_after_the_misses_in_a_row(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    scene.found = (NAS,)
    st.api.scan()
    scene.found = ()
    for _ in range(GONE_AFTER - 1):
        assert st.api.scan() is False, "сервер исчез с первого пропуска"
        assert st.api.state().own == ("NAS",)
    assert st.api.scan() is True
    assert st.api.state().own == ()
    assert _names(scene.said("svc")[-1]) == [], "исчезновение не сказано серверу"


def test_a_server_back_before_the_last_miss_starts_the_count_over(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    scene.found = (NAS,)
    st.api.scan()
    for _ in range(2):
        scene.found = ()
        for _ in range(GONE_AFTER - 1):
            st.api.scan()
        scene.found = (NAS,)
        st.api.scan()
    assert st.api.state().own == ("NAS",), "возвращение сервера не сбросило счёт пропусков"
    assert len(scene.said("svc")) == 1


def test_a_failed_scan_is_not_a_miss(tmp_path):
    st, scene, _ = svc_stand(tmp_path)
    scene.found = (NAS,)
    st.api.scan()
    scene.refuse("dns.mdns_browse")
    for _ in range(GONE_AFTER + 1):
        assert st.api.scan() is False
    assert st.api.state().own == ("NAS",), "обзор не удался — а свой сервер стёрт"


def test_without_own_subnets_the_function_is_off(tmp_path):
    st, _, _ = svc_stand(tmp_path, Scene(lan_subnets=()))
    st.api.scan()
    smb = st.api.state()
    assert smb is not None and smb.active is False


def test_a_list_found_offline_goes_on_connect(tmp_path):
    st, scene, part = svc_stand(tmp_path, Scene(online=False))
    scene.found = (NAS,)
    st.api.scan()
    scene.online = True
    part.opened(server_now())
    assert scene.said("svc") and _names(scene.said("svc")[-1]) == ["NAS"], "свой список не ушёл при подключении"


def test_the_first_scan_is_asked_of_the_scheduler_two_to_five_minutes_after_start(tmp_path):
    st, _, _ = svc_stand(tmp_path)
    (start,) = [s for s in st.built.starts if s.name == "gw.svc.first"]
    start.run()
    assert st.sched.requests == [("after", "gw.svc.scan", 120, 180)], "первый обзор — не через 2–5 мин"
