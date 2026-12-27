"""Канон своих списков от сервера и сверка файлов: когда канон применяется, что значит пропавший файл, поломки.

Цена ошибки: канон, пришедший раньше, чем сервер разобрал свежую правку, затирает её старым списком; режим
выключили (файлов нет) — и весь список уходит удалениями, пустея на всех шлюзах; поломку диска на шлюзе никто
не просит повторить, и свои списки пусты до переподключения канала (дни); отказ сервера по домену принят за
поломку и повторяется вечно.
"""
from __future__ import annotations

import threading

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan import ownlists, reasons
from awgbot.proto.errors import HostRefusal

from ._make import GEN, Scene, handler, own_set, own_stand, synced


def test_an_empty_gateway_takes_the_first_canon_at_once(tmp_path):
    st, scene, part = own_stand(tmp_path)
    handler(part, "own_set")(own_set({"a.example.org": "vpn", "b.example.org": "ru"}, ver=1, upto=("", 0)))
    (call,) = scene.calls("lan.domain_sync")
    assert (set(call["vpn"]), set(call["ru"])) == ({"a.example.org"}, {"b.example.org"})
    acks = scene.said("own_ack")
    assert acks and acks[-1]["ok"] is True


def test_a_canon_that_misses_own_edits_is_not_applied(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    st.api.edit("add", ("b.example.org",))
    run, n, _, _ = scene.events()[-1]
    syncs = len(scene.calls("lan.domain_sync"))
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=2, upto=(run, n - 1)))
    assert len(scene.calls("lan.domain_sync")) == syncs, "канон без своей правки затёр её старым списком"
    assert "b.example.org" in scene.vpn
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=2, upto=("other-run", n + 5)))
    assert len(scene.calls("lan.domain_sync")) == syncs, "канон чужого запуска принят за учёт своих правок"
    handler(part, "own_set")(own_set({"a.example.org": "vpn", "b.example.org": "vpn", "c.example.org": "ru"},
                                     ver=3, upto=(run, n)))
    assert len(scene.calls("lan.domain_sync")) == syncs + 1, "канон, учевший все правки, не применён"
    own, _ = st.api.observe(scene.probe())
    assert own.pending == 0


def test_hello_names_the_fingerprint_of_the_applied_canon(tmp_path):
    st, scene, part = own_stand(tmp_path)
    items = {"a.example.org": "vpn"}
    handler(part, "own_set")(own_set(items, ver=4, upto=("", 0)))
    want = ownlists.digest(GEN, 4, ownlists.clean(items), ("", 0))
    assert part.hello().get("own_hash") == want


def test_a_missing_file_is_never_a_removal(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn", "b.example.org": "ru"})
    sent = len(scene.events())
    scene.files = False
    st.api.tick(None)
    own, _ = st.api.observe(scene.probe())
    assert [e for e in scene.events()[sent:] if e[3] == "del"] == [], "пропавший файл ушёл удалениями"
    assert own.pending == 0


@pytest.mark.parametrize("gone", ["vpn", "ru"])
def test_one_missing_file_is_no_files_and_never_a_removal(tmp_path, gone):
    """Нет одного из двух файлов — «файлов нет» (признак службы хоста): по одному отпечатку это неотличимо от правки,
    а список помощника без файла читался бы как удаление всех его записей."""
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn", "b.example.org": "ru"})
    sent = len(scene.events())
    scene.absent = {gone}
    st.api.tick(None)
    own, _ = st.api.observe(scene.probe())
    assert scene.events()[sent:] == [], f"пропавший файл «{gone}» ушёл правками: {scene.events()[sent:]}"
    assert own.pending == 0
    scene.absent = set()
    st.api.tick(None)
    assert scene.events()[sent:] == [], "файл вернулся тем же — а серверу ушли правки"


def test_a_canon_with_one_missing_file_is_refused_as_no_files(tmp_path):
    st, scene, part = own_stand(tmp_path)
    scene.absent = {"ru"}
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    assert scene.notes()[-1] == "no_helper", "канон при одном пропавшем файле не отвергнут как «файлов нет»"
    assert scene.calls("lan.domain_sync") == [], "канон лёг поверх недостающего файла"


def test_an_edit_past_the_agent_becomes_an_edit_to_the_server(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    scene.vpn.add("b.example.org")
    st.api.tick(None)
    assert ("b.example.org", "vpn") in [(d, k) for _, _, d, k in scene.events()], "правка мимо агента потеряна"


def test_an_unchanged_fingerprint_reads_no_lists(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    st.api.tick(None)
    lists = len(scene.calls("lan.domain_list"))
    st.api.tick(None)
    assert len(scene.calls("lan.domain_list")) == lists, "отпечаток тот же — а списки читаются целиком"


def test_a_canon_broken_on_the_gateway_is_acked_as_such_and_marked_for_a_retry(tmp_path):
    """Поломка записи на шлюзе (входной файл помощнику не лёг — 4.2.0: «ошибка записи файла») — повод просить
    повтор."""
    st, scene, part = own_stand(tmp_path)
    scene.ends["landomain"] = ("refused", "input_write")
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    ack = scene.said("own_ack")[-1]
    assert ack["ok"] is False
    assert reasons.parse_reason("own", ack.get("why")).c == "write"
    assert scene.notes() and scene.notes()[-1] != "", "поломка на шлюзе не отмечена — повтор не попросят"
    own, _ = st.api.observe(scene.probe())
    assert own.sync == "failed"


def test_no_space_and_a_read_only_disk_are_marked_by_their_own_words(tmp_path):
    """Служба хоста не записала канон: `ENOSPC` — `no_space`, `EROFS` — `read_only` (слово системы, не «ввод-вывод»)."""
    st, scene, part = own_stand(tmp_path)
    for detail, want in (("ENOSPC", "no_space"), ("EROFS", "read_only")):
        scene.fail["lan.domain_sync"] = HostRefused(HostRefusal(op="lan.domain_sync", code="failed", why="write",
                                                                detail=detail))
        handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
        assert reasons.parse_reason("own", scene.said("own_ack")[-1].get("why")).c == "write"
        assert scene.notes()[-1] == want


def test_a_helper_refusal_by_content_is_not_marked_for_a_retry(tmp_path):
    """Помощник отказал и вернул файлы (4.2.0: текст скрипта, не «ошибка записи») — повтором не лечится: просьба раз
    в десять минут была бы маячком."""
    st, scene, part = own_stand(tmp_path)
    scene.ends["landomain"] = ("refused", "write_reverted")
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    assert scene.said("own_ack")[-1]["ok"] is False
    assert all(n == "" for n in scene.notes()), "отказ помощника по содержимому отмечен как поломка"


def test_when_the_channel_says_it_is_time_the_gateway_asks_for_the_canon_with_an_empty_own_ev(tmp_path):
    st, scene, part = own_stand(tmp_path)
    scene.ends["landomain"] = ("refused", "input_write")
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    st.api.tick(None)
    assert [b for b in scene.said("own_ev") if not b["ev"]] == [], "просьба ушла раньше, чем канал сказал «пора»"
    scene.channel.reset("retry_due").answer_with("retry_due", lambda delivery: delivery == "own")
    st.api.tick(None)
    asks = [b for b in scene.said("own_ev") if not b["ev"]]
    assert len(asks) == 1 and asks[0]["run"], "шлюз не попросил канон снова словом own_ev без правок"


def test_a_canon_refused_for_missing_files_is_asked_again_only_when_the_files_are_there(tmp_path):
    st, scene, part = own_stand(tmp_path)
    scene.files = False
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    assert scene.notes()[-1] == "no_helper", "отказ «файлов нет» не отмечен для просьбы, когда файлы лягут"
    scene.channel.reset("retry_due").answer_with("retry_due", lambda delivery: True)
    st.api.tick(None)
    assert not [c for c in scene.channel.calls if c.op == "retry_due"], "файлов ещё нет — а канал уже спрашивают"
    scene.files = True
    st.api.tick(None)
    assert [b for b in scene.said("own_ev") if not b["ev"]], "файлы легли — а канон не попросили снова"


def test_an_applied_canon_clears_the_mark(tmp_path):
    st, scene, part = own_stand(tmp_path)
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    assert scene.notes() and scene.notes()[-1] == "", "применённый канон не снял отметку поломки"


def test_a_server_rejection_is_not_a_breakage_on_the_gateway(tmp_path):
    st, scene, part = own_stand(tmp_path)
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0),
                                     rej=(("10.0.0.1", "not_domain"),)))
    assert all(n == "" for n in scene.notes()), "отказ сервера принят за поломку на шлюзе"
    own, _ = st.api.observe(scene.probe())
    assert own.sync == "rejected" and [r.domain for r in own.rejected] == ["10.0.0.1"]


def test_state_counts_and_sync(tmp_path):
    st, scene, part = own_stand(tmp_path, Scene(vpn=(), ru=()))
    synced(st, scene, part, {"a.example.org": "vpn", "b.example.org": "ru", "c.example.org": "vpn"})
    own, checks = st.api.observe(scene.probe())
    assert (own.vpn, own.ru, own.active, own.sync) == (2, 1, True, "synced")
    assert checks and all(c.group == "own" for c in checks)


def test_sync_off_compares_nothing(tmp_path):
    st, scene, part = own_stand(tmp_path)
    synced(st, scene, part, {"a.example.org": "vpn"})
    scene.lan_mode = False
    scene.vpn.add("b.example.org")
    sent = len(scene.events())
    st.api.tick(None)
    own, _ = st.api.observe(scene.probe())
    assert own.sync == "off" and own.active is False
    assert scene.events()[sent:] == [], "синхронизация выключена — а правка мимо агента ушла серверу"


def test_the_fill_task_is_declared(tmp_path):
    st, _, _ = own_stand(tmp_path)
    assert "gw.own.fill" in [t.name for t in st.built.tasks]


def test_the_module_emits_no_events(tmp_path):
    st, scene, part = own_stand(tmp_path)
    scene.ends["landomain"] = ("refused", "write_reverted")
    handler(part, "own_set")(own_set({"a.example.org": "vpn"}, ver=1, upto=("", 0)))
    st.api.observe(scene.probe())
    st.api.tick(None)
    assert st.events.kinds() == [], "свои списки событий не выпускают — состояние видно в мониторе"


def test_the_idle_fill_task_sleeps_until_it_is_woken_and_ends_on_the_stop(tmp_path, monkeypatch):
    """Ждущая задача не просыпается по часам: на шлюзе это было 86 400 побудок в сутки. Остановка будит её сама."""
    st, _, _ = own_stand(tmp_path)
    task = next(t for t in st.built.tasks if t.name == "gw.own.fill")
    waits: list[float | None] = []
    waiting = threading.Event()
    real = threading.Condition.wait

    def wait(self, timeout=None):
        if threading.current_thread() is thread:
            waits.append(timeout)
            waiting.set()
        return real(self, timeout)
    stop = threading.Event()
    thread = threading.Thread(target=task.run, args=(stop,), daemon=True)
    monkeypatch.setattr(threading.Condition, "wait", wait)
    thread.start()
    assert waiting.wait(5)
    stop.set()
    assert task.wake is not None
    task.wake()
    thread.join(5)
    assert not thread.is_alive() and waits == [None], "срок ожидания — это побудки в покое"
