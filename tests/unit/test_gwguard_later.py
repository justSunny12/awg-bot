"""Фасад обвязки шлюза у агента (`infra/gwguard`): отказ «повторить позже»,
итог транзакции аплинка тремя исходами, строгое чтение строк юнита и
ожидание задания сопряжения.

`later` — отказ временный, действие не исполнено и исход известен: обвязка
занята (`busy`) или core не запущен (`unavailable` с `absent | connect |
unsent`). Прочие отказы — по существу. По этому признаку транзакция аплинка
у агента решает, стирать ли журнал отката.

Core — в том же процессе над подставным хостом (`core_inproc`), отказ core
целиком — подставная вызывающая сторона `_Refusing`.

Цена ошибки:
- «core не запущен» принят за отказ по существу — журнал отката стёрт, а
  прежний аплинк так и не вернулся: на шлюзе новые ключи при старом конфиге;
- настоящий отказ принят за «позже» — откат повторяется каждым тактом вечно;
- чтение строк юнита отказало, а фасад ответил «пусто» — журнал записал «строк
  не было», и откат снял бы ключи признания вовсе;
- итог сопряжения не дождались — человек видит отказ, а обвязка доходит сама;
  ждали без предела — агент висит.
"""
from __future__ import annotations

import os
import threading

import pytest

from awgbot.common import config
from awgbot.infra import coreclient, gwguard
from awgbot.infra.gwguard import script as gwscript
from awgbot.proto.errors import RemoteError
from tests.corekit import File
from tests.unit._gw_unit_common import UNIT_TEXT, gw_lock, on_setup
from tests.unit.test_core_link_gw import KEY_A, KEY_B, UNIT_PATH, UPLINK, _hold

pytestmark = pytest.mark.unit


class _Refusing:
    """Core, отказывающий любой операцией одним и тем же отказом."""

    def __init__(self, name, data):
        self.error = (name, data)
        self.calls = []

    @property
    def via(self):
        return "core"

    def call(self, method, params=None, **kw):
        self.calls.append(method)
        raise RemoteError(*self.error, via="core")


@pytest.fixture()
def gw(core_inproc, tmp_path, monkeypatch):
    core_inproc.host.files[UNIT_PATH] = File(UNIT_TEXT.encode(), 0o600)
    core_inproc.runs = []
    core_inproc.answer = lambda run: (0, "uplink: installed\n")
    on_setup(core_inproc.host, lambda run: (core_inproc.runs.append(run), core_inproc.answer(run))[1])
    monkeypatch.setattr(config, "GW_LINK_CONF", str(tmp_path / "awglink.conf"))
    return core_inproc


def _uplink_file(tmp_path):
    p = tmp_path / "uplink.next"
    p.write_text(UPLINK, encoding="utf-8")
    return str(p)


LATER = [("busy", {"why": "script", "seconds": 0}), ("busy", {"why": "ours"}), ("busy", {"why": "job"}),
         ("unavailable", {"why": "absent"}), ("unavailable", {"why": "connect"}), ("unavailable", {"why": "unsent"})]
FINAL = [("unavailable", {"why": "scripts"}), ("unavailable", {"why": "jobs"}), ("failed", {"why": "timeout"}),
         ("invalid", {"path": "conf", "why": "whitelist"}), ("denied", {"why": "class"})]


# ── признак «повторить позже» ───────────────────────────────────────────────

@pytest.mark.parametrize("name, data", LATER, ids=lambda v: v if isinstance(v, str) else v.get("why"))
def test_busy_and_core_not_running_are_later_in_both_routes(tmp_path, name, data):
    """Обвязка занята или core не запущен — `GwGuardLater` (`later`) и у
    скриптов (`uplink_begin`), и у nft/юнита (`unit_env_strict`)."""
    coreclient.use(_Refusing(name, data))
    with pytest.raises(gwguard.GwGuardError) as ei:
        gwguard.uplink_begin(_uplink_file(tmp_path), "awg0", {}, 0)
    assert ei.value.later is True and isinstance(ei.value, gwguard.GwGuardLater), (name, data, ei.value)
    with pytest.raises(gwguard.GwGuardError) as ei2:
        gwguard.unit_env_strict()
    assert ei2.value.later is True, (name, data, ei2.value)
    if name == "busy":
        assert "занята" in str(ei.value), "агент узнаёт занятость по слову — оно пропало"


@pytest.mark.parametrize("name, data", FINAL, ids=lambda v: v if isinstance(v, str) else v.get("why"))
def test_other_refusals_are_not_later(tmp_path, name, data):
    """Отказ по существу (нет скриптов, срок, форма, права) — не «позже»:
    повтор ничего не даст."""
    coreclient.use(_Refusing(name, data))
    with pytest.raises(gwguard.GwGuardError) as ei:
        gwguard.uplink_begin(_uplink_file(tmp_path), "awg0", {}, 0)
    assert ei.value.later is False and not isinstance(ei.value, gwguard.GwGuardLater), (name, data)
    with pytest.raises(gwguard.GwGuardError) as ei2:
        gwguard.unit_env_strict()
    assert ei2.value.later is False, (name, data)
    assert f"служба хоста отказала ({name}" in str(ei2.value), str(ei2.value)


@pytest.mark.parametrize("why, words", [("script", "обвязка занята другим прогоном (script)"),
                                        ("ours", "обвязка занята другим прогоном (ours)"),
                                        ("pool", "юнит обвязки: служба хоста занята (pool)"),
                                        ("executor", "юнит обвязки: служба хоста занята (executor)"),
                                        ("in_flight", "юнит обвязки: служба хоста занята (in_flight)"),
                                        ("", "юнит обвязки: служба хоста занята")])
def test_only_the_plumbing_lock_is_called_busy_plumbing(why, words):
    """«Обвязка занята» — только о замке обвязки (скрипт юнита, своя транзакция).
    Занятые соединения и исполнитель core — «служба хоста занята»: человек не
    ищет прогон обвязки, которого нет. Временным остаётся любой `busy`, а имя и
    причина отказа лежат в `code`/`why`."""
    coreclient.use(_Refusing("busy", {"why": why} if why else {"retry": True}))
    with pytest.raises(gwguard.GwGuardError) as ei:
        gwguard.unit_env_strict()
    assert str(ei.value) == words, str(ei.value)
    assert ei.value.later is True and (ei.value.code, ei.value.why) == ("busy", why), ei.value


def test_set_sync_tells_a_missing_set_by_the_refusal_not_by_its_text():
    """Набора или таблицы нет (`invalid{why: absent}`) — `set_sync` отвечает
    False (прежняя обвязка); иной отказ той же операции — ошибка."""
    coreclient.use(_Refusing("invalid", {"why": "absent"}))
    assert gwguard.set_sync("peer_nets4", {"10.9.0.0/24"}) is False
    coreclient.use(_Refusing("invalid", {"why": "shape"}))
    with pytest.raises(gwguard.GwGuardError) as ei:
        gwguard.set_sync("peer_nets4", {"10.9.0.0/24"})
    assert (ei.value.code, ei.value.why) == ("invalid", "shape"), ei.value


def test_a_write_error_of_the_host_reaches_the_person_in_words_without_a_path():
    """Ошибка записи у core приходит словом errno — фасад переводит его
    человеку; пути в отказе нет."""
    coreclient.use(_Refusing("failed", {"why": "write", "os": "ENOSPC"}))
    with pytest.raises(OSError) as ei:
        gwguard.write_env(SSH_FILTER="1")
    assert str(ei.value) == "firewall.env: служба хоста отказала (failed, write, ENOSPC) — нет места на диске", str(ei.value)


def test_an_uplink_file_that_cannot_be_read_is_a_gwguard_error_before_core(tmp_path):
    """Файл конфига аплинка не прочитался — `GwGuardError`, а не `OSError` мимо
    вызывающего: тот ловит только ошибку пакета. До core дело не дошло."""
    r = _Refusing("failed", {})
    coreclient.use(r)
    with pytest.raises(gwguard.GwGuardError, match="конфиг аплинка не прочитан") as ei:
        gwguard.uplink_begin(str(tmp_path / "нет-такого"), "awg0", {}, 0)
    assert ei.value.later is False and r.calls == [], r.calls


def test_a_plain_error_is_not_later():
    assert gwguard.GwGuardError("x").later is False and gwguard.GwGuardLater("x").later is True


# ── итог транзакции: ok | failed | later ────────────────────────────────────

def test_uplink_end_commit_is_ok_and_releases_the_lock(gw, tmp_path):
    ok, _ = gwguard.uplink_begin(_uplink_file(tmp_path), "awg0", {"GATEWAY_PUBKEY": KEY_A}, 0)
    assert ok and gw_lock(gw).held
    gw.answer = lambda run: (0, "uplink: committed\n")
    assert gwguard.uplink_end("awg0", True, restore={"GATEWAY_PUBKEY": KEY_B}) == ("ok", "uplink: committed")
    assert gwguard.unit_env("GATEWAY_PUBKEY") == KEY_A, "commit вернул прежние строки юнита"
    assert not gw_lock(gw).held


def test_uplink_end_revert_puts_back_the_lines_from_the_journal(gw, tmp_path):
    """Откат возвращает строки юнита из журнала: значение — строкой, `None` —
    строки не было (снять)."""
    gwguard.uplink_begin(_uplink_file(tmp_path), "awg0", {"GATEWAY_PUBKEY": KEY_A, "GATEWAY_PREV_PUBKEY": KEY_B}, 0)
    gw.answer = lambda run: (0, "uplink: reverted\n")
    how, out = gwguard.uplink_end("awg0", False, restore={"GATEWAY_PUBKEY": KEY_B, "GATEWAY_PREV_PUBKEY": None})
    assert (how, out) == ("ok", "uplink: reverted")
    env = gwguard.unit_env_all()
    assert env["GATEWAY_PUBKEY"] == KEY_B and "GATEWAY_PREV_PUBKEY" not in env, env
    assert [r.mode for r in gw.runs] == ["--uplink", "--uplink-revert"]


def test_uplink_end_with_a_failing_script_is_failed_with_the_reason(gw, tmp_path):
    gwguard.uplink_begin(_uplink_file(tmp_path), "awg0", {}, 0)
    gw.answer = lambda run: (1, "ОШИБКА: аплинк на прежнем конфиге не поднялся\n")
    how, out = gwguard.uplink_end("awg0", False)
    assert how == "failed" and "не поднялся" in out, (how, out)
    assert not gw_lock(gw).held


def test_uplink_end_while_the_setup_is_held_by_a_foreign_run_is_later(gw, monkeypatch):
    """Начала у core нет, обвязку держит прогон юнита: итог не исполнен —
    `later`, скрипт не звали."""
    from awgbot.core.link import gw as G
    monkeypatch.setattr(G, "RECOVER_WAIT_S", 0.0)
    lock = gw_lock(gw)
    fd = _hold(lock._path)
    try:
        how, out = gwguard.uplink_end("awg0", False, restore={"GATEWAY_PUBKEY": KEY_B})
    finally:
        os.close(fd)
    assert how == "later" and "занята" in out, (how, out)
    assert gw.runs == [] and gwguard.unit_env("GATEWAY_PUBKEY") == "AAAAPUBKEY="


@pytest.mark.parametrize("name, data, want", [
    ("unavailable", {"why": "absent"}, "later"),
    ("unavailable", {"why": "connect"}, "later"),
    ("unavailable", {"why": "unsent"}, "later"),
    ("busy", {"why": "ours"}, "later"),
    ("busy", {"why": "script", "seconds": 45}, "later"),
    # вызов оборвался посреди или не уложился в срок: исход неизвестен, но итог
    # идемпотентен — повтор, а не стёртый журнал отката
    ("timeout", {}, "later"),
    ("timeout", {"why": "call"}, "later"),
    ("unavailable", {"why": "io"}, "later"),
    ("unavailable", {"why": "closed"}, "later"),
    ("unavailable", {"why": "write"}, "later"),
    # отказ по существу: повтор ничего не даст
    ("unavailable", {"why": "scripts"}, "failed"),
    ("failed", {"why": "timeout"}, "failed"),
    ("failed", {"cmd": "routing-gw-setup.sh", "code": 1}, "failed"),
    ("invalid", {"path": "uplink_if", "why": "shape"}, "failed"),
    ("denied", {"why": "class"}, "failed"),
], ids=lambda v: v if isinstance(v, str) else (v.get("why") or v.get("cmd") or "-"))
def test_uplink_end_outcome_follows_the_refusal(name, data, want):
    coreclient.use(_Refusing(name, data))
    how, out = gwguard.uplink_end("awg0", False, restore={"GATEWAY_PUBKEY": KEY_B})
    assert how == want and out, (how, out)


@pytest.mark.parametrize("name, data", [("timeout", {"why": "call"}), ("unavailable", {"why": "io"}),
                                        ("failed", {"why": "timeout"}), ("invalid", {"path": "x", "why": "shape"})],
                         ids=["timeout", "io", "failed", "invalid"])
def test_a_core_refusal_carries_its_name_and_reason(tmp_path, name, data):
    """Отказ core несёт имя и причину (`code`, `why`): по ним итог аплинка
    отличает обрыв посреди вызова от отказа по существу, не разбирая текст."""
    coreclient.use(_Refusing(name, data))
    with pytest.raises(gwguard.GwGuardError) as ei:
        gwguard.uplink_begin(_uplink_file(tmp_path), "awg0", {}, 0)
    assert (ei.value.code, ei.value.why) == (name, data["why"]), (ei.value.code, ei.value.why)
    assert ei.value.later is False, "обрыв посреди начала — не «позже»: исход начала неизвестен"


@pytest.mark.parametrize("name, data", LATER, ids=lambda v: v if isinstance(v, str) else v.get("why"))
def test_later_refusals_stay_later_whatever_their_fields(tmp_path, name, data):
    coreclient.use(_Refusing(name, data))
    with pytest.raises(gwguard.GwGuardLater) as ei:
        gwguard.uplink_begin(_uplink_file(tmp_path), "awg0", {}, 0)
    assert ei.value.later is True
    assert gwguard.uplink_end("awg0", False)[0] == "later"


def test_a_plain_error_has_no_core_fields():
    e = gwguard.GwGuardError("x")
    assert (e.code, e.why, e.later) == ("", "", False)


def test_uplink_end_of_the_guest_does_not_reach_core(monkeypatch):
    r = _Refusing("failed", {})
    coreclient.use(r)
    monkeypatch.setattr(config, "GUEST", True)
    how, out = gwguard.uplink_end("awg0", False)
    assert how == "failed" and "гостевой" in out and r.calls == []


# ── строгое чтение строк юнита ──────────────────────────────────────────────

def test_unit_env_strict_reads_the_lines(gw):
    env = gwguard.unit_env_strict()
    assert env["GATEWAY_PUBKEY"] == "AAAAPUBKEY=" and env["GATEWAY_PREV_PUBKEY"] == "", env


def test_unit_env_strict_raises_where_unit_env_all_says_empty():
    """Прежнее чтение на отказе отвечает «пусто»; строгое — отказом: журнал
    отката не запишет «строк не было» вместо «не прочиталось»."""
    coreclient.use(_Refusing("failed", {"why": "read"}))
    assert gwguard.unit_env_all() == {}
    with pytest.raises(gwguard.GwGuardError):
        gwguard.unit_env_strict()


def test_unit_env_strict_of_the_guest_is_a_refusal(monkeypatch):
    r = _Refusing("failed", {})
    coreclient.use(r)
    monkeypatch.setattr(config, "GUEST", True)
    with pytest.raises(gwguard.GwGuardError, match="гостевой"):
        gwguard.unit_env_strict()
    assert r.calls == []


# ── сопряжение: задание и ожидание его итога ────────────────────────────────

def test_join_finish_waits_for_the_job_over_several_polls(gw, monkeypatch):
    """Прогон после сопряжения — заданием core; фасад опрашивает `job.wait`,
    пока задание не кончится, и отдаёт его итог."""
    monkeypatch.setattr(gwscript, "JOIN_POLL_S", 0)
    go = threading.Event()

    def answer(run):
        assert go.wait(5)
        return 0, "link: restarted\n"
    gw.answer = answer
    threading.Timer(0.3, go.set).start()
    ok, out = gwguard.join_finish(8787)
    assert (ok, out) == (True, "link: restarted"), (ok, out)
    assert gw.calls.count("job.wait") >= 2, f"итог взят без ожидания: {gw.calls}"
    assert [r.mode for r in gw.runs] == ["--apply"]


def test_join_finish_gives_up_after_its_ceiling(gw, monkeypatch):
    """Задание не кончилось за общий предел — отказ словами с пределом, а не
    вечное ожидание; второе сопряжение, пока первое идёт, — «занята»."""
    monkeypatch.setattr(gwscript, "JOIN_POLL_S", 0)
    monkeypatch.setattr(gwscript, "JOIN_FINISH_TOTAL_S", 0)
    go = threading.Event()
    gw.answer = lambda run: (go.wait(5), (0, ""))[1]
    try:
        ok, out = gwguard.join_finish(8787)
        assert ok is False and "не закончилась за 0 мин" in out, out
        ok2, out2 = gwguard.join_finish(8787)
        assert ok2 is False and "занята" in out2, out2
    finally:
        go.set()


def test_join_finish_job_failure_is_the_script_reason(gw):
    gw.answer = lambda run: (1, "ОШИБКА: пакеты не поставились\n")
    ok, out = gwguard.join_finish(8787)
    assert ok is False and "пакеты не поставились" in out, out
