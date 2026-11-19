"""Снимок состояния шлюза на сервере (`slots.md` I.4 `snap`/`delta`, I.5, II.3 `snapshot`, `channel`; правила 26,
27): приём полного снимка и дельты через `snapshot.sanitize` (закрытый перечень полей, «`null` — поле исчезло»),
разрыв нумерации — `ask{snap}`; чтение `snapshot` и факты `Channel` из последнего снимка; каждый снимок — каждому
исполнителю `Rider`; снимок переживает сессию.

Цена ошибки: поле, которое шлюз убрал, вечно висит на карточке (бот шлюза «есть», адрес в сети старый); дельта
поверх пропущенной дельты даёт снимок, которого у шлюза не было, и документ сверяется с ним; мусор из чужого
снимка доходит до экрана и до команд для роутера; резерв не узнаёт свежий взгляд шлюза на кворум.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire.gwchan import snapshot
from awgbot.proto.errors import ApiError

from .._make import moment, why
from ..cfg._make import ADAPTERS, Sess, knock


def _session(w, n=1):
    w.usable_slot(n)
    return Sess(w, n)


def test_a_slot_without_a_snapshot_reads_none(w):
    """«Не было» — `None` и `has_snap = False`, а не пустой снимок: показ говорит «шлюз ещё не прислал»."""
    w.usable_slot(1)
    assert w.slots.snapshot(1) is None
    ch = w.slots.channel(1)
    assert (ch.has_snap, ch.snapshot_at, ch.egress_ok, ch.lan_addr, ch.bot) == (False, None, None, None, None)


def test_a_snapshot_is_taken_through_sanitize(w):
    s = _session(w)
    body = {"agent_version": "5.0.0", "rev": 1, "awg_generation": 2, "egress_ok": True, "lan_addr": "192.168.50.2",
            "adapters": ADAPTERS, "boot_id": "b0"}
    s.raw("snap", body)
    s.settle()
    # поле `ts` снимка — `ts` конверта (момент отправки по часам шлюза): у слова снимка это одно поле
    sent = {**body, "ts": int(w.clock.now().timestamp())}
    assert w.slots.snapshot(1) == snapshot.of(snapshot.sanitize(sent))
    ch = w.slots.channel(1)
    assert (ch.has_snap, ch.snapshot_at) == (True, moment(w.clock.now()))
    assert (ch.awg_generation, ch.egress_ok, ch.lan_addr) == (2, True, "192.168.50.2")
    assert ch.bot == m.BotIdent(provider="telegram", handle="gw_one_bot", name="Gw one")


def test_fields_outside_the_list_and_junk_values_are_dropped(w):
    """Снимок недоверенный: поле вне перечня отброшено, адрес в сети не IPv4 — пусто (он уходит в команды для
    роутера), короткое имя бота не по форме — пусто (оно идёт в ссылку)."""
    s = _session(w)
    s.raw("snap", {"agent_version": "5.0.0", "rev": 1, "verdicts": ["DUMMY"], "lan_addr": "192.168.1.2; reboot",
                   "adapters": [{"p": "telegram", "handle": "bad handle!", "name": "Gw"}]})
    s.settle()
    snap = w.slots.snapshot(1)
    assert snap is not None and snap.lan_addr == "" and snap.adapters is not None
    assert [a.handle for a in snap.adapters] == [""]
    assert "verdicts" not in snapshot.FIELDS


def test_a_delta_changes_only_its_fields_and_null_removes_one(w):
    s = _session(w)
    s.snap(egress_ok=True, lan_addr="192.168.50.2", awg_generation=2)
    s.delta(lan_addr=None, egress_ok=False)
    s.settle()
    snap = w.slots.snapshot(1)
    assert snap is not None
    assert (snap.lan_addr, snap.egress_ok, snap.awg_generation) == (None, False, 2), \
        "«поле исчезло» не сняло поле или дельта затронула чужие поля"


def test_a_gap_in_the_delta_numbering_asks_for_the_whole_snapshot(w):
    """Дельта не со следующим номером — сервер шлёт `ask{snap}` и дельту не накладывает."""
    s = _session(w)
    s.snap(egress_ok=True)
    s.delta(rev=5, egress_ok=False)
    words = s.settle()
    assert [msg.body for msg in words if msg.kind == "ask"] == [{"what": "snap"}]
    snap = w.slots.snapshot(1)
    assert snap is not None and snap.egress_ok is True, "дельта поверх пропуска наложена"


def test_a_full_snapshot_replaces_the_former_one(w):
    s = _session(w)
    s.snap(egress_ok=True, lan_addr="192.168.50.2")
    s.snap(egress_ok=False)
    s.settle()
    snap = w.slots.snapshot(1)
    assert snap is not None and (snap.egress_ok, snap.lan_addr) == (False, None)


def test_every_rider_gets_each_snapshot(w):
    """Каждый принятый снимок — каждому семейству `Rider` (резерв берёт `rsv`, `quo`, `srv_ep`)."""
    s = _session(w)
    s.snap(egress_ok=True)
    s.delta(egress_ok=False)
    s.settle()
    for family in ("upd", "quorum", "restore"):
        got = w.trail.of(f"rider.{family}.snapshot")
        assert [a["slot"] for a in got] == [1, 1], f"{family}: снимки не дошли"
        assert got[-1]["snap"].egress_ok is False, f"{family}: отдан снимок до дельты"


def test_the_snapshot_survives_the_session(w):
    s = _session(w)
    s.snap(egress_ok=True)
    s.settle()
    s.close()
    w.tick("slots.liveness")
    snap = w.slots.snapshot(1)
    assert snap is not None and snap.egress_ok is True, "снимок пропал вместе с сессией"
    assert w.slots.channel(1).has_snap is True


def test_no_bot_is_the_decision_or_an_empty_adapter_list_not_missing_data(w):
    """Правило 27: снимок без адаптеров — «бота нет»; снимок без поля — «не знаю», а не «нет»."""
    s = _session(w)
    s.snap(egress_ok=True)
    s.settle()
    assert w.slots.channel(1).no_bot is False, "«нет данных» превратилось в «бота нет»"
    s.snap(adapters=[])
    s.settle()
    ch = w.slots.channel(1)
    assert (ch.no_bot, ch.bot) == (True, None)


def test_the_last_snapshot_of_a_slot_that_went_to_another_line_stays(w):
    """Слот стал «голой карточкой» — его снимок прежний, отвечает последним известным."""
    s = _session(w)
    s.snap(egress_ok=True, lan_addr="192.168.50.2")
    s.settle()
    s.close()
    assert [msg.kind for msg in knock(w, 1)] == ["need_release"]
    assert w.slots.get(1).usable is False
    snap = w.slots.snapshot(1)
    assert snap is not None and snap.lan_addr == "192.168.50.2"


def test_snapshot_of_a_missing_slot_is_no_slot(w):
    with pytest.raises(ApiError) as e:
        w.slots.snapshot(5)
    assert why(e) == ("failed", "no_slot")
