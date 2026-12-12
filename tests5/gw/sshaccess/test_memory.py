"""Что модуль помнит между тактами: цепочки таблицы последнего обхода (обвязка нового образца), владелец конфига
sshd и сброс этой памяти «Статусом»; обращения к службе хоста — до своих записей.

Цена ошибки: сразу после старта агента или при отказе чтения итога обвязки включение фильтра отвечает «обвязка
старого образца», хотя цепочка стоит, — «не узнать» становится «нет»; администратор поменял владельца конфига в OMV,
нажал «Статус» — а строка SSH ещё десять минут показывает прежнего; шаг такта держит замок записи базы, пока ждёт
перевыставление обвязки, и слова канала получают «база занята».
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import NEW_CHAINS, OLD_CHAINS, Scene, fw, gw_ssh_stand, table, walk, watch_tx


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


# ── обвязка нового образца — по цепочкам таблицы последнего обхода ───────────

def test_the_filter_goes_on_by_the_chains_of_the_last_walk(tmp_path):
    """Таблица последнего обхода цепочку фильтра несёт — фильтр включается."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False}))
    walk(st, scene, NEW_CHAINS)
    fw(st).enable()
    assert scene.file.get("ssh_filter") is True and "ssh_filter" in scene.reasserted()


def test_before_the_first_walk_the_filter_is_not_refused_as_old_plumbing(tmp_path):
    """Такта ещё не было — «не узнать»: отказ общей формы службы хоста, а не `old_plumbing`; файл не тронут."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False}))
    e = refused(fw(st).enable)
    assert (e.name, e.data.get("via"), e.data.get("op")) == ("unavailable", "core", "fw.gw_table"), e.data
    assert scene.file.get("ssh_filter") is False and scene.reasserted() == []


def test_an_unread_table_of_the_last_walk_is_unknown_not_old(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False}))
    walk(st, scene, NEW_CHAINS)
    walk(st, scene, None)
    e = refused(fw(st).enable)
    assert (e.name, e.data.get("op")) == ("unavailable", "fw.gw_table"), e.data
    assert scene.file.get("ssh_filter") is False


def test_old_chains_of_the_last_walk_are_old_plumbing(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False}))
    walk(st, scene, OLD_CHAINS)
    with pytest.raises(ApiError) as e:
        fw(st).enable()
    assert _why(e) == ("failed", "old_plumbing")


def test_a_table_read_and_absent_is_no_plumbing_not_unknown_nor_old(tmp_path):
    """Таблицу прочитали, а её нет (обвязку сняли) — это знание, а не «не узнать», и не «старого образца»: включение
    фильтра отказывает своим кодом, экран называет «обвязки нет», файл не тронут."""
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22, "ssh_filter": False}))
    st.api.follow(scene.probe(table(present=False, chains=())))
    with pytest.raises(ApiError) as e:
        fw(st).enable()
    assert _why(e) == ("failed", "no_plumbing")
    assert scene.file.get("ssh_filter") is False
    assert st.api.always().plumbing == "none"


def test_always_names_the_new_plumbing_by_the_chains_of_the_last_walk(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    walk(st, scene, NEW_CHAINS)
    assert st.api.always().plumbing == "new"
    walk(st, scene, OLD_CHAINS)
    assert st.api.always().plumbing == "old"


def test_always_with_the_table_unknown_is_a_refusal_not_old_plumbing(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path, Scene(file={"ssh_port": 22}))
    e = refused(st.api.always)
    assert (e.name, e.data.get("op")) == ("unavailable", "fw.gw_table"), e.data
    walk(st, scene, None)
    e = refused(st.api.always)
    assert (e.name, e.data.get("op")) == ("unavailable", "fw.gw_table"), e.data


# ── «Статус» забывает статику ────────────────────────────────────────────────

def test_forget_static_makes_the_next_screen_read_the_owner_live(tmp_path):
    """Как в 4.2.0: «Статус» сбрасывает и память SSH — владельца конфига sshd и правила файервола OMV."""
    scene = Scene(file={"ssh_port": 22}, owner="")
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    walk(st, scene)
    assert st.api.always().omv_rules == 0
    scene.owner, scene.omv_rules = "omv", 4
    assert st.api.always().omv_rules == 0, "память владельца не держится — тест проверяет не то"
    st.api.forget_static()
    assert st.api.always().omv_rules == 4, "после «Статуса» владелец конфига — из памяти, а не живьём"


def test_forget_static_touches_nothing_on_the_host(tmp_path):
    st, scene, _ = gw_ssh_stand(tmp_path)
    st.api.forget_static()
    assert scene.ops() == []


# ── сначала читай, потом пиши ────────────────────────────────────────────────

def test_the_tick_step_calls_the_host_and_reasserts_outside_any_transaction(tmp_path):
    """sshd ушёл на другой порт: шаг пишет файл, перевыставляет обвязку (до 90 с), спрашивает владельца — и только
    потом короткой транзакцией ставит отметку и событие."""
    scene = Scene(file={"ssh_port": 22}, listening=(22,))
    st, scene, _ = gw_ssh_stand(tmp_path, scene)
    watch_tx(st, scene)
    st.api.follow(scene.probe(table(ports=(22,), chains=NEW_CHAINS)))
    scene.listening = (2222,)
    st.api.follow(scene.probe(table(ports=(22,), chains=NEW_CHAINS)))
    assert "gw.host.reassert" in scene.ops() and st.events.kinds(), "сценарий смены порта не прошёл"
    assert scene.under_tx == [], f"служба хоста позвана внутри транзакции: {scene.under_tx}"
