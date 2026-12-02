"""Транзакция аплинка при отказе записи в базу агента и при конфиге, отвергнутом службой хоста по форме.

Цена ошибки: журнал, не убранный после удачной пробы, обрывает транзакцию до итога — замок обвязки остаётся у службы
хоста до предельного срока, а оставшийся журнал потом откатывает рабочий, уже проверенный аплинк; отказ записи в
откате — исключение вместо «откат отложен», и такт не узнаёт, что откат надо довести; конфиг, отвергнутый белым
списком до любых изменений, ведёт к лишнему откату под коротким замком и к пояснению «не поднялся — вернул прежний»
вместо «не применён».
"""
from __future__ import annotations

import sqlite3

import pytest

from awgbot.agent.gw.host.store import UPLINK_TXN
from awgbot.agent.kernel.errors import WriteBusy
from awgbot.agent.kernel.state import State
from awgbot.core.link.model import UplinkKeys

from ._make import NEW_PUB, UPLINK_NEW, UPLINK_PUB, UPLINK_TEXT, Scene, host_stand, ran, refusal, uplink_conf


class _Db:
    """Запись журнала транзакции аплинка в базу агента отказывает, пока `full` (как при кончившемся месте)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, put: bool = False, drop: bool = True,
                 busy: bool = False) -> None:
        self.full = True
        self.busy = busy                             # отказ замка записи ядра вместо ошибки базы
        self.tried: list[str] = []
        real_put, real_delete = State.put, State.delete

        def put_(st: State, key: str, value: str, *, skip_same: bool = False) -> bool:
            if key == UPLINK_TXN and put and self.full:
                self.tried.append("put")
                raise self._error()
            return real_put(st, key, value, skip_same=skip_same)

        def delete_(st: State, key: str) -> None:
            if key == UPLINK_TXN and drop and self.full:
                self.tried.append("drop")
                raise self._error()
            real_delete(st, key)

        monkeypatch.setattr(State, "put", put_)
        monkeypatch.setattr(State, "delete", delete_)

    def _error(self) -> Exception:
        if not self.busy:
            return sqlite3.OperationalError("database or disk is full")
        e = WriteBusy()
        e.__cause__ = sqlite3.OperationalError("database is locked")
        return e


def _dead_uplink() -> Scene:
    scene = Scene(uplink_after="none")
    scene.uplink_age(600)
    return scene


# ── журнал после удачной пробы ───────────────────────────────────────────────
def test_a_journal_not_dropped_after_a_good_probe_still_commits(tmp_path, monkeypatch):
    st, scene = host_stand(tmp_path)
    db = _Db(monkeypatch)
    got = st.api.uplink_put(uplink_conf())
    assert got.state == "applied"
    assert db.tried == ["drop"]
    assert [c["commit"] for c in scene.calls("link.gw_uplink_end")] == [True], "итог транзакции не отдан"
    assert not scene.lock_held, "замок обвязки остался у службы хоста"
    assert scene.uplink == UPLINK_NEW and scene.env.gateway_pubkey == NEW_PUB


def test_the_kept_journal_of_a_committed_transaction_is_not_rolled_back_in_this_process(tmp_path, monkeypatch):
    st, scene = host_stand(tmp_path)
    db = _Db(monkeypatch)
    st.api.uplink_put(uplink_conf())
    db.full = False                                  # база снова пишет
    assert st.api.uplink_recover() is None
    assert [c["commit"] for c in scene.calls("link.gw_uplink_end")] == [True], "рабочий аплинк откатан по журналу"
    assert scene.uplink == UPLINK_NEW and scene.env.gateway_pubkey == NEW_PUB
    assert st.api.uplink_recover() is None and len(scene.calls("link.gw_uplink_end")) == 1, "журнал не убран"


def test_a_next_transaction_after_a_kept_journal_goes_as_usual(tmp_path, monkeypatch):
    st, scene = host_stand(tmp_path)
    db = _Db(monkeypatch)
    st.api.uplink_put(uplink_conf())
    db.full = False
    assert st.api.uplink_put(uplink_conf(text=UPLINK_TEXT, pub=UPLINK_PUB, prev="")).state == "applied"
    assert [c["commit"] for c in scene.calls("link.gw_uplink_end")] == [True, True], \
        "между транзакциями откатан зафиксированный аплинк"


# ── первая запись журнала ────────────────────────────────────────────────────
def test_a_journal_that_cannot_be_written_before_the_start_is_refused_and_nothing_is_touched(tmp_path, monkeypatch):
    """Журнал не лёг в базу до любых изменений на хосте — транзакция не начинается: `refused` с кодом «не записано»,
    ни начала у службы хоста, ни отката, прежний аплинк и прежние ключи признания на месте."""
    st, scene = host_stand(tmp_path)
    db = _Db(monkeypatch, put=True, drop=False)
    got = st.api.uplink_put(uplink_conf())
    assert (got.state, got.why) == ("refused", "write"), got
    assert "disk is full" in got.detail
    assert db.tried == ["put"]
    assert "link.gw_uplink_begin" not in scene.ops() and "link.gw_uplink_end" not in scene.ops(), scene.ops()
    assert scene.uplink == UPLINK_TEXT and scene.env.gateway_pubkey == UPLINK_PUB
    db.full = False
    assert st.api.uplink_recover() is None, "после отказа первой записи остался журнал"
    assert st.api.uplink_put(uplink_conf()).state == "applied", "база снова пишет — а транзакция не идёт"


# ── запись журнала в откате ──────────────────────────────────────────────────
def test_a_journal_not_dropped_after_the_revert_is_revert_pending_and_the_tick_finishes_it(tmp_path, monkeypatch):
    st, scene = host_stand(tmp_path, _dead_uplink())
    db = _Db(monkeypatch)
    got = st.api.uplink_put(uplink_conf())
    assert got.state == "revert_pending", got
    assert scene.uplink == UPLINK_TEXT, "прежний конфиг не вернулся"
    db.full = False
    back = st.api.uplink_recover()
    assert back is not None and back.ok
    end = scene.calls("link.gw_uplink_end")[-1]
    assert end["commit"] is False and end["restore"] == UplinkKeys(pub=UPLINK_PUB, prev_pub=None)
    assert (scene.env.gateway_pubkey, scene.env.gateway_prev_pubkey) == (UPLINK_PUB, None)
    assert st.api.uplink_recover() is None


def test_a_pending_mark_that_cannot_be_written_still_leaves_revert_pending(tmp_path, monkeypatch):
    scene = _dead_uplink()
    scene.ends.append(refusal("link.gw_uplink_end", "busy", "script", ""))
    st, _ = host_stand(tmp_path, scene)
    db = _Db(monkeypatch, put=True, drop=False)
    db.full = False
    scene.on("link.gw_uplink_end", lambda **_: setattr(db, "full", True))
    got = st.api.uplink_put(uplink_conf())
    assert got.state == "revert_pending", got
    assert db.tried == ["put"]
    db.full = False
    back = st.api.uplink_recover()
    assert back is not None and back.ok, "журнал без отметки потерялся"


def test_a_journal_not_dropped_after_a_substantive_revert_refusal_is_revert_pending(tmp_path, monkeypatch):
    scene = _dead_uplink()
    scene.ends.append(refusal("link.gw_uplink_end", "invalid", "shape", ""))
    st, _ = host_stand(tmp_path, scene)
    _Db(monkeypatch)
    assert st.api.uplink_put(uplink_conf()).state == "revert_pending"


# ── конфиг, отвергнутый службой хоста по форме ───────────────────────────────
@pytest.mark.parametrize("why", ["whitelist", "shape"])
def test_a_conf_the_host_refuses_by_its_form_is_refused_without_a_revert(tmp_path, why):
    scene = Scene()
    scene.begins.append(refusal("link.gw_uplink_begin", "invalid", why, ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf())
    assert (got.state, got.why) == ("refused", why), got
    assert "link.gw_uplink_end" not in scene.ops(), "лишний откат после отказа формы"
    assert st.api.uplink_recover() is None, "после отказа формы остался журнал"
    assert scene.uplink == UPLINK_TEXT and scene.env.gateway_pubkey == UPLINK_PUB


def test_an_unknown_begin_refusal_is_still_rolled_back(tmp_path):
    """Отказ начала, кроме «занята» и формы, — исход неизвестен: откат полный, как прежде."""
    scene = Scene()
    scene.begins.append(refusal("link.gw_uplink_begin", "timeout", "", ""))
    st, _ = host_stand(tmp_path, scene)
    got = st.api.uplink_put(uplink_conf())
    assert got.state == "reverted"
    assert [c["commit"] for c in scene.calls("link.gw_uplink_end")] == [False]


def test_a_script_refusal_before_install_stays_refused(tmp_path):
    scene = Scene()
    scene.begins.append(ran("refused", why="conf_rejected", text="DUMMY"))
    st, _ = host_stand(tmp_path, scene)
    assert st.api.uplink_put(uplink_conf()).state == "refused"


# ── замок записи не взят ─────────────────────────────────────────────────────
def test_a_journal_refused_the_write_lock_before_the_start_is_refused_with_the_text_of_the_database(tmp_path,
                                                                                                     monkeypatch):
    """Отказ замка записи — тот же «не записано»: `refused{why: write}`, `detail` — текст базы, а не слова ядра;
    служба хоста не звана."""
    st, scene = host_stand(tmp_path)
    db = _Db(monkeypatch, put=True, drop=False, busy=True)
    got = st.api.uplink_put(uplink_conf())
    assert (got.state, got.why) == ("refused", "write"), got
    assert got.detail == "database is locked", got.detail
    assert db.tried == ["put"]
    assert "link.gw_uplink_begin" not in scene.ops() and "link.gw_uplink_end" not in scene.ops(), scene.ops()


def test_a_journal_refused_the_write_lock_after_the_revert_is_revert_pending(tmp_path, monkeypatch):
    st, scene = host_stand(tmp_path, _dead_uplink())
    db = _Db(monkeypatch, busy=True)
    got = st.api.uplink_put(uplink_conf())
    assert got.state == "revert_pending", got
    assert db.tried == ["drop"]
    db.full = False
    back = st.api.uplink_recover()
    assert back is not None and back.ok
