"""Свои списки, когда служба хоста не ответила: «не узнать» не становится «выключено», «старого образца» или нулём;
шаг такта и шаг после него; обращения к службе хоста — вне транзакции базы.

Цена ошибки: канон пришёл, пока служба хоста перезапускалась, — сервер видит «VPN-транзит выключен», на шлюзе
красная поломка, повтора нет до следующей сессии, а обвязку зря перезапускают; панель считает списки пустыми, хотя
их просто не прочитали; человек правит три домена и видит итог по одному без пометки; отложенный канон держит замок
записи базы до 150 с, и слова канала получают «база занята».
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.gw.own import edits
from awgbot.agent.wire.gwchan import reasons

from ._make import Scene, handler, own_set, own_stand, refusal, synced, watch_tx


def _unit_unread(scene: Scene) -> None:
    scene.gw_host.reset("env").raises("env", refusal("link.gw_env"))


def _reasserts(scene: Scene) -> list[str]:
    return [str(a["why"]) for op, a in scene.journal if op == "gw.host.reassert"]


# ── канон при «не узнать» ────────────────────────────────────────────────────

def test_a_canon_with_the_unit_unread_is_a_host_refusal_not_off(tmp_path):
    st, scene, part = own_stand(tmp_path)
    _unit_unread(scene)
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    ack = scene.said("own_ack")[-1]
    assert ack["ok"] is False
    assert reasons.parse_reason("own", ack.get("why")).c == "host", "юнит не прочитан — а серверу «выключено»"
    assert scene.calls("lan.domain_sync") == [] and _reasserts(scene) == []


def test_a_canon_with_the_unit_unread_is_marked_for_a_retry_and_breaks_nothing_on_the_gateway(tmp_path):
    """Сервер за сессию тот же канон второй раз сам не пришлёт: отметка повтора есть; поломки на шлюзе нет — проверка
    своих списков не краснеет."""
    st, scene, part = own_stand(tmp_path)
    _unit_unread(scene)
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    assert scene.notes() and scene.notes()[-1] != "", "повтор не отмечен — канон не попросят до новой сессии"
    scene.gw_host.reset("env").answer_with("env", scene.env)
    own, checks = st.api.observe(scene.probe())
    assert own.sync != "failed" and all(c.ok is not False for c in checks), "«не узнать» записано поломкой"


def test_the_retry_after_an_unread_unit_asks_for_the_canon_when_the_channel_says_so(tmp_path):
    st, scene, part = own_stand(tmp_path)
    _unit_unread(scene)
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    scene.gw_host.reset("env").answer_with("env", scene.env)
    scene.channel.reset("retry_due").answer_with("retry_due", lambda delivery: delivery == "own")
    st.api.tick(None)
    assert [b for b in scene.said("own_ev") if not b["ev"]], "канон после «не узнать» не попросили снова"


def test_a_canon_with_the_helper_unread_is_a_host_refusal_without_a_reassert(tmp_path):
    """Помощник не прочитан — не «старого образца»: обвязка не перевыставляется, канон не откладывается."""
    st, scene, part = own_stand(tmp_path)
    scene.refuse("lan.lists_state", "failed", "read")
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    ack = scene.said("own_ack")[-1]
    assert ack["ok"] is False and reasons.parse_reason("own", ack.get("why")).c == "host"
    assert _reasserts(scene) == [], "помощник не прочитан — а обвязку перевыставили"
    assert scene.calls("lan.domain_sync") == []
    assert scene.notes() and scene.notes()[-1] != ""


def test_an_old_helper_is_still_reasserted_and_the_canon_deferred(tmp_path):
    """Помощник прочитан и полного списка не умеет — как прежде: перевыставление и отложенный канон."""
    st, scene, part = own_stand(tmp_path)
    scene.own_sync = False
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    assert _reasserts(scene) == ["own_lists"]
    scene.own_sync = True
    st.api.tick(None)
    assert len(scene.calls("lan.domain_sync")) == 1, "отложенный канон не применён, когда помощник обновился"


def test_a_deferred_canon_with_the_helper_unread_waits_without_a_reassert(tmp_path):
    st, scene, part = own_stand(tmp_path)
    scene.own_sync = False
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    before = len(_reasserts(scene))
    scene.refuse("lan.lists_state", "failed", "read")
    st.api.tick(None)
    assert len(_reasserts(scene)) == before, "помощник не прочитан — а отложенный канон перевыставил обвязку"
    assert scene.calls("lan.domain_sync") == []
    scene.allow("lan.lists_state")
    scene.own_sync = True
    st.api.tick(None)
    assert len(scene.calls("lan.domain_sync")) == 1, "отложенный канон потерян после «не узнать»"


# ── счётчики и итог правки ───────────────────────────────────────────────────

def test_unread_counts_are_none_not_zero(tmp_path):
    st, scene, part = own_stand(tmp_path, Scene(vpn=(), ru=()))
    synced(st, scene, part, {"a.example.org": "vpn", "b.example.org": "ru"})
    own, _ = st.api.observe(scene.probe())
    assert (own.vpn, own.ru) == (1, 1)
    scene.refuse("lan.lists_state", "failed", "read")
    own, _ = st.api.observe(scene.probe())
    assert (own.vpn, own.ru) == (None, None), "счётчики не прочитаны — а панель считает списки пустыми"
    assert st.api.state() == own, "непрочитанные счётчики записаны иначе, чем отданы"


def test_an_edit_with_an_unread_result_says_so(tmp_path):
    """Правка прошла, а построчный итог помощника не прочитан: исходы годных доменов не выдумываются, а итог честно
    помечен — не «по нулю доменов без пометки»."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    scene.refuse("lan.domain_result", "failed", "exit")
    edited = st.api.edit("add", ("a.example.org", "b.example.org", "not a domain"))
    assert edited.unread is True
    assert [r.outcome for r in edited.results] == ["not_domain"]
    assert scene.vpn == {"a.example.org", "b.example.org"}


def test_an_edit_with_its_result_read_is_not_marked(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {})
    assert st.api.edit("add", ("a.example.org",)).unread is False


# ── шаг такта и шаг после него ───────────────────────────────────────────────

def test_the_tick_step_only_reads_the_state_and_the_after_step_reconciles(tmp_path):
    """Шаг такта монитора — состояние и проверка; сверка файлов с отправкой серверу — шаг после такта: в такте нет
    ни чтения файлов помощником, ни слов серверу."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    scene.vpn.add("b.example.org")
    sent = len(scene.events())
    calls = len(scene.journal)
    st.api.observe(scene.probe())
    assert scene.events()[sent:] == [], "шаг такта отправил правки"
    assert not {op for op, _ in scene.journal[calls:]} & {"lan.domain_print", "lan.domain_list", "lan.domain_sync"}
    st.api.tick(None)
    assert ("b.example.org", "vpn") in [(d, k) for _, _, d, k in scene.events()[sent:]]


def test_the_host_is_called_outside_any_transaction(tmp_path):
    """Сначала читай, потом пиши: ни сверка, ни отложенный канон (задание полного списка — до 150 с,
    перевыставление обвязки), ни применение канона, ни шаг такта не держат замок записи базы, пока ждут службу
    хоста."""
    st, scene, part = own_stand(tmp_path)
    watch_tx(st, scene)
    synced(st, scene, part, {"a.example.org": "vpn"})
    scene.own_sync = False                                       # помощник старого образца — канон откладывается
    handler(part, "own_set")(own_set({"a.example.org": "vpn", "c.example.org": "ru"}, ver=9, upto=("", 0)))
    scene.own_sync = True
    st.api.tick(None)                                                # отложенный канон применяется
    scene.vpn.add("b.example.org")                               # правка мимо агента
    st.api.observe(scene.probe())
    st.api.tick(None)
    st.api.edit("ru", ("d.example.org",))
    assert "lan.domain_sync" in scene.ops() and "gw.host.reassert" in scene.ops()
    assert scene.under_tx == [], f"служба хоста позвана внутри транзакции: {scene.under_tx}"


@pytest.mark.parametrize("how", ["lists", "host"])
def test_a_busy_host_is_a_retry_and_not_a_breakage(tmp_path, how):
    """Помощник своих списков ждёт сборку фидов и выходит «занято»: канон придёт ещё раз по просьбе шлюза."""
    st, scene, part = own_stand(tmp_path)
    if how == "lists":
        scene.ends["landomain"] = ("failed", "lists_busy")
    else:
        scene.refuse("lan.domain_sync", "busy", "job")
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    ack = scene.said("own_ack")[-1]
    assert ack["ok"] is False and reasons.parse_reason("own", ack.get("why")).c == "host"
    assert scene.notes()[-1] == "io"
    own, checks = st.api.observe(scene.probe())
    assert own.sync != "failed" and all(c.ok is not False for c in checks), "«занято» записано поломкой"


def test_an_edit_made_while_the_queue_is_being_sent_is_not_lost(tmp_path, monkeypatch):
    """Очередь читается и пишется целиком: правка другого потока ждёт замка, а не ложится между чтением и записью."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    scene.online = False
    st.api.edit("add", ["b.example.org"])
    ctx = part._ctx
    done = threading.Event()
    side = threading.Thread(target=lambda: (st.api.edit("add", ["c.example.org"]), done.set()), daemon=True)
    read = edits.outgoing

    def slow(c):
        got = edits.pending(c)
        side.start()
        early = done.wait(0.5)                           # правка рядом: ждёт замка — не успеет
        monkeypatch.setattr(edits, "outgoing", read)
        edits.pending_set(c, got)                        # запись прочитанного — как у `sent_at`
        assert not early, "правка легла между чтением и записью очереди"
        return read(c)
    monkeypatch.setattr(edits, "outgoing", slow)
    edits.push(ctx)
    side.join(10)
    names = {str(e[1]) for e in edits.events_of(edits.pending(ctx))}
    assert {"b.example.org", "c.example.org"} <= names
