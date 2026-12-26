"""Правка своих списков одним действием (`edit`): исходы по доменам, отсев не-доменов, отправка серверу, хвост итога.

Цена ошибки: адрес с `https://` или путём уходит помощнику — правка отвергнута целиком, и годные домены рядом не
встают; правка не уходит серверу, если бот остановился между правкой и отправкой (Г-3); итог обещает «уйдёт
другим шлюзам», когда синхронизация выключена или других шлюзов нет; одна и та же правка уходит серверу дважды.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import Scene, handler, own_set, own_stand, server_now, synced


def _outcomes(edited) -> dict[str, str]:
    return {r.domain: r.outcome for r in edited.results}


def test_an_edit_gives_an_outcome_per_domain_and_goes_to_the_server_at_once(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    edited = st.api.edit("add", ("a.example.org",))
    assert _outcomes(edited) == {"a.example.org": "added"}
    assert [c["cmd"] for c in scene.calls("lan.domain_edit")] == ["add"]
    assert [(d, k) for _, _, d, k in scene.events()] == [("a.example.org", "vpn")], "правка не ушла серверу"
    assert edited.tail == "online"


@pytest.mark.parametrize(("cmd", "kind"), [("ru", "ru"), ("del", "del")])
def test_the_kind_of_the_edit_follows_the_command(tmp_path, cmd, kind):
    st, scene, part = own_stand(tmp_path, Scene(vpn=("a.example.org",)))
    synced(st, scene, part, {"a.example.org": "vpn"})
    before = len(scene.events())
    st.api.edit(cmd, ("a.example.org",))
    assert [(d, k) for _, _, d, k in scene.events()[before:]] == [("a.example.org", kind)]


@pytest.mark.parametrize("bad", ["bad domain!", "-a.example.org", "10.0.0.1", "a..example.org", "localhost"])
def test_a_non_domain_is_sifted_out_by_code_and_the_rest_applies(tmp_path, bad):
    """Что после чистки ввода не домен по правилу провода (адрес IPv4 тоже — как в 4.2.0), — исход `not_domain`,
    помощнику и серверу не уходит; годные домены той же правки применяются."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    edited = st.api.edit("add", (bad, "b.example.org"))
    assert _outcomes(edited).get(bad) == "not_domain", "не-домен не отсеян кодом причины"
    assert _outcomes(edited).get("b.example.org") == "added", "годный домен рядом с не-доменом не встал"
    sent = [tuple(c["domains"]) for c in scene.calls("lan.domain_edit")]
    assert sent == [("b.example.org",)], "не-домен ушёл помощнику"
    assert [d for _, _, d, _ in scene.events()] == ["b.example.org"], "не-домен ушёл серверу"


@pytest.mark.parametrize("raw", ["https://a.example.org", "a.example.org/path", "http://a.example.org/x?y=1",
                                 "www.a.example.org", "A.Example.ORG"])
def test_a_scheme_a_path_www_and_case_are_cleaned_off_as_in_the_helper(tmp_path, raw):
    """Ввод чистится, как его всегда чистил помощник своих списков (4.2.0): схема, путь и `www.` срезаются,
    регистр — строчный; дальше это обычный домен."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    edited = st.api.edit("add", (raw,))
    assert _outcomes(edited) == {"a.example.org": "added"}
    assert [tuple(c["domains"]) for c in scene.calls("lan.domain_edit")] == [("a.example.org",)]
    assert [(d, k) for _, _, d, k in scene.events()] == [("a.example.org", "vpn")]


def test_only_non_domains_touch_nothing(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    edited = st.api.edit("add", ("https://bad domain!/x",))
    assert _outcomes(edited) == {"https://bad domain!/x": "not_domain"}
    assert scene.calls("lan.domain_edit") == [] and scene.events() == []
    assert edited.tail == ""


def test_numbers_of_edits_grow_within_the_run_and_sent_edits_are_not_repeated(tmp_path):
    """Номера растут в пределах запуска; новая правка уходит вместе с ещё не подтверждёнными (сервер отличает их по
    номерам, как в 4.2.0), а такт уже ушедшее не повторяет — это был бы маячок."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    st.api.edit("add", ("a.example.org",))
    st.api.edit("ru", ("b.example.org",))
    sent = scene.said("own_ev")
    assert len(sent) == 2
    first, second = sent
    assert first["run"] == second["run"], "две правки одного запуска ушли под разными метками"
    n1 = {ev[1]: ev[0] for ev in first["ev"]}                                       # type: ignore[union-attr,index]
    n2 = {ev[1]: ev[0] for ev in second["ev"]}                                      # type: ignore[union-attr,index]
    assert n2.get("a.example.org") == n1["a.example.org"], "неподтверждённая правка ушла под другим номером"
    assert n2["b.example.org"] > n1["a.example.org"], "номера правок в запуске не растут"
    st.api.tick(None)
    st.api.tick(None)
    assert len(scene.said("own_ev")) == 2, "отправленная правка уходит снова на каждом такте"


def test_an_edit_offline_waits_for_the_session_and_goes_on_connect(tmp_path):
    st, scene, part = own_stand(tmp_path, Scene(online=False))
    synced(st, scene, part, {})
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
    st, scene, part = own_stand(tmp_path, Scene(standby=False))
    synced(st, scene, part, {})
    edited = st.api.edit("add", ("a.example.org",))
    assert edited.tail == ""
    assert [(d, k) for _, _, d, k in scene.events()] == [("a.example.org", "vpn")], \
        "других шлюзов нет — а правка не ушла серверу (канон хранит он)"


def test_before_the_first_canon_an_edit_waits_for_it_and_goes_as_init(tmp_path):
    """Как в 4.2.0: базы ещё нет — правкой правка не уходит (и хвоста итога нет); первый канон возьмёт весь свой
    список правками `init`."""
    st, scene, part = own_stand(tmp_path)
    edited = st.api.edit("add", ("a.example.org",))
    assert edited.tail == "" and scene.events() == []
    handler(part, "own_set")(own_set({}, ver=1, upto=("", 0)))
    sent = scene.said("own_ev")
    assert sent and [list(ev)[1:] for ev in sent[-1]["ev"]] == [["a.example.org", "vpn", True]]  # type: ignore[union-attr]
    assert scene.said("own_ack") == [], "канон без своего списка применён раньше, чем сервер его учёл"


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


# ── набор адресов сразу не наполнен ──────────────────────────────────────────

def test_a_skipped_fill_is_a_written_edit_with_the_unfilled_mark(tmp_path):
    """Помощник записал списки, а набор не перестроил (`fill_skipped`): исходы по доменам и отправка серверу — как у
    обычной правки, но признак `unfilled` стоит — иначе домен, перенесённый в туннель, молча идёт мимо VPN."""
    scene = Scene(ru=("a.example.org",))
    scene.warns["landomain"] = ("fill_skipped",)
    st, scene, part = own_stand(tmp_path, scene)
    synced(st, scene, part, {"a.example.org": "ru"})
    before = len(scene.events())
    edited = st.api.edit("add", ("a.example.org",))
    assert edited.unfilled, "набор не наполнен — а итог как у обычной правки"
    assert _outcomes(edited) == {"a.example.org": "added"} and edited.tail == "online"
    assert [(d, k) for _, _, d, k in scene.events()[before:]] == [("a.example.org", "vpn")], \
        "записанная правка не ушла серверу"


@pytest.mark.parametrize("warns", [(), ("uplink_unseen",)], ids=["none", "other"])
def test_no_unfilled_mark_without_the_skipped_fill(tmp_path, warns):
    scene = Scene()
    scene.warns["landomain"] = warns
    st, _, _ = own_stand(tmp_path, scene)
    assert st.api.edit("add", ("a.example.org",)).unfilled is False


def test_only_non_domains_carry_no_unfilled_mark(tmp_path):
    scene = Scene()
    scene.warns["landomain"] = ("fill_skipped",)
    st, scene, _ = own_stand(tmp_path, scene)
    assert st.api.edit("add", ("bad domain!",)).unfilled is False
    assert scene.calls("lan.domain_edit") == []


def test_a_hand_edit_of_the_files_before_the_canon_is_not_lost(tmp_path):
    """Домен дописан в файл руками после последнего такта, и тут пришёл канон: правка уходит серверу, файл цел."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    st.api.tick(True)
    scene.vpn.add("hand.example.org")
    run = st.api._ctx.run_id()
    n = len(scene.calls("lan.domain_sync"))
    handler(part, "own_set")(own_set({"a.example.org": "vpn", "b.example.org": "vpn"}, ver=5, upto=(run, 0)))
    assert "hand.example.org" in scene.vpn, "канон стёр правку, о которой никто не узнал"
    assert len(scene.calls("lan.domain_sync")) == n
    assert [d for _, _, d, _ in scene.events()][-1:] == ["hand.example.org"], "правка не ушла серверу"
