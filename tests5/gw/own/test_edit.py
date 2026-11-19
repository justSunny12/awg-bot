"""Правка своих списков одним действием (`edit`): исходы по доменам, отсев не-доменов, отправка серверу, хвост итога.

Цена ошибки: адрес с `https://` или путём уходит помощнику — правка отвергнута целиком, и годные домены рядом не
встают; правка не уходит серверу, если бот остановился между правкой и отправкой (Г-3); итог обещает «уйдёт
другим шлюзам», когда синхронизация выключена или других шлюзов нет; одна и та же правка уходит серверу дважды.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import Scene, handler, own_set, own_stand, server_now


def _outcomes(edited) -> dict[str, str]:
    return {r.domain: r.outcome for r in edited.results}


def test_an_edit_gives_an_outcome_per_domain_and_goes_to_the_server_at_once(tmp_path):
    st, scene, _ = own_stand(tmp_path)
    edited = st.api.edit("add", ("a.example.org",))
    assert _outcomes(edited) == {"a.example.org": "added"}
    assert [c["cmd"] for c in scene.calls("lan.domain_edit")] == ["add"]
    assert [(d, k) for _, _, d, k in scene.events()] == [("a.example.org", "vpn")], "правка не ушла серверу"
    assert edited.tail == "online"


@pytest.mark.parametrize(("cmd", "kind"), [("ru", "ru"), ("del", "del")])
def test_the_kind_of_the_edit_follows_the_command(tmp_path, cmd, kind):
    st, scene, _ = own_stand(tmp_path, Scene(vpn=("a.example.org",)))
    st.api.edit(cmd, ("a.example.org",))
    assert [(d, k) for _, _, d, k in scene.events()] == [("a.example.org", kind)]


@pytest.mark.parametrize("bad", ["https://a.example.org", "a.example.org/path", "http://a.example.org/x?y=1",
                                 "bad domain!", "-a.example.org"])
def test_a_domain_with_a_scheme_or_path_is_sifted_out_by_code_and_the_rest_applies(tmp_path, bad):
    st, scene, _ = own_stand(tmp_path)
    edited = st.api.edit("add", (bad, "b.example.org"))
    assert _outcomes(edited).get(bad) == "not_domain", "не-домен не отсеян кодом причины"
    assert _outcomes(edited).get("b.example.org") == "added", "годный домен рядом с не-доменом не встал"
    sent = [tuple(c["domains"]) for c in scene.calls("lan.domain_edit")]
    assert sent == [("b.example.org",)], "не-домен ушёл помощнику"
    assert [d for _, _, d, _ in scene.events()] == ["b.example.org"], "не-домен ушёл серверу"


def test_only_non_domains_touch_nothing(tmp_path):
    st, scene, _ = own_stand(tmp_path)
    edited = st.api.edit("add", ("https://a.example.org/x",))
    assert _outcomes(edited) == {"https://a.example.org/x": "not_domain"}
    assert scene.calls("lan.domain_edit") == [] and scene.events() == []
    assert edited.tail == ""


def test_numbers_of_edits_grow_within_the_run_and_sent_edits_are_not_repeated(tmp_path):
    st, scene, _ = own_stand(tmp_path)
    st.api.edit("add", ("a.example.org",))
    st.api.edit("ru", ("b.example.org",))
    sent = scene.said("own_ev")
    assert len(sent) == 2
    first, second = sent
    assert first["run"] == second["run"], "две правки одного запуска ушли под разными метками"
    n1 = [ev[0] for ev in first["ev"]]                                              # type: ignore[union-attr,index]
    n2 = [ev[0] for ev in second["ev"]]                                             # type: ignore[union-attr,index]
    assert max(n1) < min(n2), "номера правок в запуске не растут"
    assert [ev[1] for ev in second["ev"]] == ["b.example.org"], "отправленная правка ушла второй раз"  # type: ignore[union-attr,index]


def test_an_edit_offline_waits_for_the_session_and_goes_on_connect(tmp_path):
    st, scene, part = own_stand(tmp_path, Scene(online=False))
    edited = st.api.edit("add", ("a.example.org",))
    assert edited.tail == "offline" and scene.events() == []
    scene.online = True
    part.opened(server_now())
    assert [(d, k) for _, _, d, k in scene.events()] == [("a.example.org", "vpn")], \
        "правка без связи не ушла при подключении"


def test_no_tail_when_sync_is_off(tmp_path):
    st, scene, _ = own_stand(tmp_path, Scene(lan_mode=False))
    edited = st.api.edit("add", ("a.example.org",))
    assert edited.tail == "" and scene.events() == []


def test_no_tail_when_nothing_changed(tmp_path):
    st, scene, _ = own_stand(tmp_path, Scene(vpn=("a.example.org",)))
    edited = st.api.edit("add", ("a.example.org",))
    assert _outcomes(edited) == {"a.example.org": "present"}
    assert edited.tail == "", "правки не было — а итог обещает её другим шлюзам"


def test_no_tail_when_the_server_said_there_are_no_other_gateways(tmp_path):
    st, scene, _ = own_stand(tmp_path, Scene(standby=False))
    edited = st.api.edit("add", ("a.example.org",))
    assert edited.tail == ""


def test_a_missing_helper_is_refused_by_its_code(tmp_path):
    scene = Scene()
    scene.refuse("lan.domain_edit", "unavailable", "script")
    st, scene, _ = own_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        st.api.edit("add", ("a.example.org",))
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_helper")
    assert scene.events() == []


def test_a_running_job_is_busy(tmp_path):
    scene = Scene()
    scene.refuse("lan.domain_edit", "busy", "job")
    st, _, _ = own_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        st.api.edit("add", ("a.example.org",))
    assert (e.value.name, e.value.data.get("why")) == ("busy", "job")


def test_an_edit_the_helper_did_not_write_is_refused_with_its_breakage(tmp_path):
    scene = Scene()
    scene.ends["landomain"] = ("refused", "untouched")
    st, scene, _ = own_stand(tmp_path, scene)
    with pytest.raises(ApiError) as e:
        st.api.edit("add", ("a.example.org",))
    assert (e.value.name, e.value.data.get("why")) == ("failed", "not_written")
    assert "broken" in e.value.data and "detail" in e.value.data
    assert scene.events() == [], "неприменённая правка ушла серверу"


def test_items_are_read_from_the_host(tmp_path):
    st, _, _ = own_stand(tmp_path, Scene(vpn=("a.example.org",), ru=("b.example.org",)))
    got = {(i.kind, i.domain) for i in st.api.items()}
    assert got == {("vpn", "a.example.org"), ("ru", "b.example.org")}


@pytest.mark.parametrize(("code", "why"), [("failed", "exit"), ("limit", "domains")])
def test_unread_items_are_a_refusal_not_an_empty_list(tmp_path, code, why):
    """Г-4: помощник не ответил — экран говорит «не прочитан», а не показывает пустой список."""
    scene = Scene(vpn=("a.example.org",))
    scene.refuse("lan.domain_list", code, why)
    st, _, _ = own_stand(tmp_path, scene)
    e = refused(st.api.items)
    assert e.name in ("unavailable", "failed", "limit"), "«не прочитан» стал пустым списком"


def test_the_canon_from_the_server_also_skips_non_domains(tmp_path):
    st, scene, part = own_stand(tmp_path)
    body = own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0),
                   raw_items=[["a.example.org", "vpn"], ["https://b.example.org/x", "vpn"]])
    handler(part, "own_set")(body)
    for call in scene.calls("lan.domain_sync"):
        assert "https://b.example.org/x" not in (*call["vpn"], *call["ru"]), "не-домен канона ушёл помощнику"
