"""Резерв сливает реплику возврата операцией договора копий (`backups.merge_return`):
вызов идёт портом `_merge_port` с отметкой `MergeMark`; отказ слияния с причиной
договора ложится в `rsv_out.merge_error` / `merge_blocked` кодом и данными, слова
уведомления строит текст по коду, а в журнал идёт исходный отказ тела; запись
прежнего вида (строка) сверяется и показывается как есть; прочий отказ — словами
исключения, пустые слова — именем класса; строка о не вставшей записи строится из
отчёта договора и не несёт «?»; отметка слитого эпизода переживает обрыв перед её
сбросом без вреда для следующего возврата.

Окружение — `merge_world` и `away` из test_reserve_return.

Цена ошибки: слияние мимо договора — правила операции (перевод отказов, отметка той же
транзакцией) обходятся, а проверены отдельно; слова исключения в состоянии — экран и
уведомление зависят от текста тела, «та же ошибка» сравнивается по фразе; «?» в итоге
возврата — администратор не узнаёт, чьё устройство переиздать; пустая причина —
первый срыв проходит тихо, как повтор.
"""
from __future__ import annotations

import html
import logging

import pytest

from awgbot.agent.backups.model import ORPHANS, PEER_FORMER, UNRULED, LostRow, MergeMark
from awgbot.domain.backup.merge import reserve as merge_mod
from awgbot.domain.notices import reserve as rn
from awgbot.domain.services.reserve import merge_ops
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.util import timeutil

from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import notices
from tests.integration.test_reserve_return import _Peers, away, merge_world

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["away", "merge_world"]

CODES = [
    {"why": PEER_FORMER},
    {"why": UNRULED, "table": "clients"},
    {"why": ORPHANS, "tables": ["devices", "traffic_monthly"]},
]


class _Port:
    """Подставной модуль копий: видит вызов и отвечает настоящей операцией или отказом."""

    def __init__(self, real, fail: BaseException | None = None) -> None:
        self.real, self.fail, self.calls = real, fail, []

    def merge_return(self, cur, base, rep, no_delete, mark=None):
        self.calls.append((cur, base, rep, no_delete, mark))
        if self.fail is not None:
            raise self.fail
        return self.real.merge_return(cur, base, rep, no_delete, mark)


def _port(w, monkeypatch, fail: BaseException | None = None) -> _Port:
    port = _Port(w.svc.agent.backups, fail)
    monkeypatch.setattr(w.svc, "_merge_port", lambda: port)
    return port


def _refused(data: dict, cause: str = "DUMMY-cause") -> ApiError:
    err = ApiError("failed", data)
    err.__cause__ = RuntimeError(cause)
    return err


def _returning(w) -> None:
    if w.svc.reserve_out() != "returning":
        w.svc.reserve_return_start("button")
    assert w.svc.rsv_get("rsv_out")["step"] == "back_req"


def _failed_once(w):
    _returning(w)
    told = notices(w.svc.reserve_released_in(rm.snapshot_blob(w.svc)))
    assert len(told) == 1 and eventkit.of(told, ev.evt_reserveSwitch_return_failed), eventkit.names(told)
    return told[0], w.svc.rsv_get("rsv_out")


# ── вызов операции ───────────────────────────────────────────────────────────

def test_the_reserve_calls_the_backups_operation_with_a_contract_mark(merge_world, monkeypatch):
    w = merge_world
    port = _port(w, monkeypatch)
    assert w.svc.reserve_released_in(rm.snapshot_blob(w.svc, gen=7)) == [("restart",)]
    assert len(port.calls) == 1, port.calls
    cur, base, _rep, no_delete, mark = port.calls[0]
    assert cur == w.svc._db_path() and base.endswith("base-7.db") and no_delete is False
    assert mark == MergeMark(merge_ops.MERGED_KEY, "7")
    assert w.svc.db.get_state(merge_ops.MERGED_KEY) == "7", "отметка легла не через операцию"


def test_the_port_is_the_backups_module_of_the_agent(merge_world):
    assert merge_world.svc._merge_port() is merge_world.svc.agent.backups


def test_a_patch_of_the_body_reaches_the_merge_through_the_operation(merge_world, monkeypatch):
    """Прежние тесты резерва подменяют слияние на теле — подмена доходит и теперь."""
    w = merge_world
    seen = []
    real = merge_mod.merge
    monkeypatch.setattr(merge_mod, "merge", lambda *a, **k: seen.append(k) or real(*a, **k))
    assert w.svc.reserve_released_in(rm.snapshot_blob(w.svc, gen=7)) == [("restart",)]
    assert seen == [{"no_delete": False, "mark": (merge_ops.MERGED_KEY, "7")}]


# ── отказы кодами ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("data", CODES, ids=lambda d: d["why"])
def test_a_contract_refusal_is_kept_as_a_code_and_told_in_words_by_it(merge_world, monkeypatch, caplog, data):
    w = merge_world
    _port(w, monkeypatch, _refused(data))
    caplog.set_level(logging.ERROR, logger="awgbot.services")
    note, out = _failed_once(w)
    assert out["state"] == "away" and out["merge_error"] == data and not out.get("merge_blocked"), out
    name = w.svc.reserve_peer_name()
    words = rn.merge_failure(data)
    assert words and data["why"] not in words, words
    assert note.text == rn.return_failed(name, data, final=False) and html.escape(words, quote=False) in note.text
    assert note.force_sound and not note.silent and note.variant == "retry"
    assert "DUMMY-cause" in caplog.text, "в журнал не попал исходный отказ тела"
    # та же причина второй раз — молча, автоматический возврат остановлен
    note, out = _failed_once(w)
    assert out["merge_error"] == data and out["merge_blocked"] == data, out
    assert note.silent and not note.force_sound and note.variant == "final"
    assert note.text == rn.return_failed(name, data, final=True)


def test_another_code_after_a_refusal_is_a_new_one(merge_world, monkeypatch):
    w = merge_world
    port = _port(w, monkeypatch, _refused(CODES[0]))
    _failed_once(w)
    port.fail = _refused(CODES[1])
    note, out = _failed_once(w)
    assert out["merge_error"] == CODES[1] and not out.get("merge_blocked") and note.force_sound, out


def test_the_real_operation_turns_the_body_refusal_into_its_code(merge_world, monkeypatch, caplog):
    """Без подставного порта: отказ тела со своей причиной переводит сама операция договора."""
    w = merge_world

    def bad(con):
        raise merge_mod.MergeError("DUMMY-body-words", UNRULED, {"table": "clients"})
    monkeypatch.setattr(merge_mod, "_check_schema", bad)
    caplog.set_level(logging.ERROR, logger="awgbot.services")
    _note, out = _failed_once(w)
    assert out["merge_error"] == {"why": UNRULED, "table": "clients"}, out
    assert "DUMMY-body-words" in caplog.text
    assert not w.svc.db.get_state(merge_ops.MERGED_KEY)


def test_a_refusal_outside_the_contract_is_kept_in_its_words(merge_world, monkeypatch):
    w = merge_world
    _port(w, monkeypatch, RuntimeError("DUMMY-disk " + "x" * 300))
    note, out = _failed_once(w)
    assert isinstance(out["merge_error"], str) and out["merge_error"].startswith("DUMMY-disk")
    assert len(out["merge_error"]) == 200, "прочий отказ — первые 200 знаков, как прежде"
    assert note.text == rn.return_failed(w.svc.reserve_peer_name(), out["merge_error"], final=False)


def test_an_empty_refusal_is_named_by_its_class_and_the_first_one_is_loud(merge_world, monkeypatch):
    class DummyFailure(Exception):
        pass
    w = merge_world
    _port(w, monkeypatch, DummyFailure())
    note, out = _failed_once(w)
    assert out["merge_error"] == "DummyFailure" and not out.get("merge_blocked"), out
    assert note.force_sound and not note.silent
    note, out = _failed_once(w)
    assert out["merge_blocked"] == "DummyFailure" and note.silent


def test_a_record_of_the_previous_kind_is_compared_and_shown_as_it_is(merge_world, monkeypatch):
    """В состоянии лежит строка прежнего вида: та же строка — повтор (молча), код — новый срыв."""
    w = merge_world
    w.svc.rsv_update("rsv_out", merge_error="DUMMY-old")
    port = _port(w, monkeypatch, RuntimeError("DUMMY-old"))
    note, out = _failed_once(w)
    assert out["merge_blocked"] == "DUMMY-old" and note.silent, out
    assert note.text == rn.return_failed(w.svc.reserve_peer_name(), "DUMMY-old", final=True)
    assert "DUMMY-old" in note.text
    w.svc.rsv_update("rsv_out", merge_error="DUMMY-old", merge_blocked="")
    port.fail = _refused(CODES[0])
    note, out = _failed_once(w)
    assert out["merge_error"] == CODES[0] and not out.get("merge_blocked") and note.force_sound, out


def test_a_successful_merge_clears_a_coded_refusal(merge_world, monkeypatch):
    w = merge_world
    port = _port(w, monkeypatch, _refused(CODES[2]))
    _failed_once(w)
    port.fail = None
    _returning(w)
    assert w.svc.reserve_released_in(rm.snapshot_blob(w.svc)) == [("restart",)]
    out = w.svc.rsv_get("rsv_out")
    assert out["merge_error"] == "" and out["merge_blocked"] == "", out


# ── строки о не вставших записях ─────────────────────────────────────────────

@pytest.mark.parametrize("row, words", [
    (LostRow(kind="orphan", table="devices", id=3, name="DUMMY-tab", owner="DUMMY-owner"),
     lambda r: rn.lost_orphan("DUMMY-tab", "DUMMY-owner", r)),
    (LostRow(kind="orphan", table="devices", id=3, name="DUMMY-tab"),
     lambda r: rn.lost_orphan("DUMMY-tab", "", r)),
    (LostRow(kind="conflict", table="devices", id=4, name="DUMMY-dev", column="address", owner="DUMMY-owner"),
     lambda r: rn.lost_device("DUMMY-dev", "DUMMY-owner", "address", r)),
    (LostRow(kind="conflict", table="devices", id=4, name="DUMMY-dev", column="public_key"),
     lambda r: rn.lost_device("DUMMY-dev", "", "public_key", r)),
    (LostRow(kind="conflict", table="clients", id=5, name="DUMMY-prof", column="subject", value="7003"),
     lambda r: rn.lost_profile("DUMMY-prof", r)),
], ids=["orphan", "orphan-no-owner", "device-address", "device-key", "profile"])
def test_a_lost_line_is_built_from_the_contract_row(away, row, words):
    line = away.svc._lost_line(row)
    assert line == words(away.svc.reserve_peer_name())
    assert "?" not in line, line


@pytest.fixture()
def clash_world(away, fake_awg, make_active_client, monkeypatch):
    """Как `merge_world`, но после снимка основа завела профиль «Лена» с устройством и профиль
    «Оля»; на резерве (реплика) их нет, зато есть профиль «Вера» на аккаунте «Оли» с
    устройством на адресе устройства «Лены»."""
    svc = away.svc
    svc.db.jrn_pass(holder="self", role="holder", why="тест: данные до переезда")
    anna = make_active_client(name="Аня", tg_id=7001)
    svc.add_device(anna.id, "Телефон")
    rm.put_base(svc, gen=7)
    lena = make_active_client(name="Лена", tg_id=7004)
    lena_dev = svc.add_device(lena.id, "Ноут")
    olya = make_active_client(name="Оля", tg_id=7003)
    address = svc.db.get_device(lena_dev.device_id).address
    rm.go_away(svc, gen=7)
    svc.reserve_return_start("button")
    away.peers = _Peers(svc, fake_awg, monkeypatch)

    def edit(db):
        db.delete_client(lena.id)
        db.delete_client(olya.id)
        cid = db.create_client("Вера", 3, "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00", "INV-vera")
        db.activate_client(cid, 7003)
        db.create_device(cid, "Планшет", "DUMMY-pub-vera", "DUMMY-psk", address)
    away.edit = edit
    return away


@pytest.mark.jrn_raw("слияние при возврате пишет живую базу сырым соединением")
def test_the_lost_lines_of_a_real_merge_name_the_owner_and_carry_no_question_mark(clash_world):
    w = clash_world
    assert w.svc.reserve_released_in(rm.snapshot_blob(w.svc, w.edit)) == [("restart",)]
    lost = w.svc.rsv_get("rsv_out")["merge_report"]["lost"]
    reserve = w.svc.reserve_peer_name()
    assert rn.lost_device("Ноут", "Лена", "address", reserve) in lost, lost
    assert rn.lost_profile("Оля", reserve) in lost, lost
    assert not [x for x in lost if "?" in x], lost


# ── отметка слитого эпизода ──────────────────────────────────────────────────

def test_a_break_before_the_mark_is_cleared_does_not_stop_the_next_return(merge_world, monkeypatch):
    """Сброс отметки — своей записью после смены состояния возврата: обрыв между ними
    оставляет отметку прошлого эпизода, а реплика следующего (поколение пакета выше)
    сливается как обычно."""
    w = merge_world
    spy = []
    real = merge_mod.merge
    monkeypatch.setattr(merge_mod, "merge", lambda *a, **k: spy.append(k) or real(*a, **k))
    assert w.svc.reserve_released_in(rm.snapshot_blob(w.svc, gen=7)) == [("restart",)]
    w.svc._out_step("relay", 300)
    w.svc.rsv_update("rsv_out", record_fact_at=timeutil.now_iso())
    real_set = w.svc.db.set_state

    def broken(key, value):
        if key == merge_ops.MERGED_KEY:
            raise OSError("DUMMY-break")
        return real_set(key, value)
    monkeypatch.setattr(w.svc.db, "set_state", broken)
    with pytest.raises(OSError, match="DUMMY-break"):
        w.svc.reserve_wiped_in()
    monkeypatch.setattr(w.svc.db, "set_state", real_set)
    assert w.svc.reserve_out() == "home" and w.svc.db.get_state(merge_ops.MERGED_KEY) == "7"
    # следующий переезд и возврат — с пакета старшего поколения
    rm.put_base(w.svc, gen=8)
    rm.go_away(w.svc, gen=8)
    w.svc.reserve_return_start("button")
    assert w.svc.reserve_released_in(rm.snapshot_blob(w.svc, gen=8)) == [("restart",)]
    assert len(spy) == 2 and w.svc.db.get_state(merge_ops.MERGED_KEY) == "8"


def test_the_mark_is_cleared_by_its_own_body_at_the_end_of_the_return(merge_world, monkeypatch):
    w = merge_world
    w.svc.reserve_released_in(rm.snapshot_blob(w.svc, gen=7))
    cleared = []
    monkeypatch.setattr(w.svc, "_merged_clear", lambda: cleared.append(w.svc.reserve_out()))
    w.svc._out_step("relay", 300)
    w.svc.rsv_update("rsv_out", record_fact_at=timeutil.now_iso())
    w.svc.reserve_wiped_in()
    assert cleared == ["home"], "сброс отметки — не после смены состояния возврата"
