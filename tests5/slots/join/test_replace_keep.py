"""Замена устройства в слоте и копия настроек шлюза: переносить ли SSH-доступ прежнего устройства, решает человек при
выдаче команды (`join_issue(…, carry_keep)`), исполняет верный код той же транзакцией, что меняет устройство слота.

Цена ошибки: правила SSH-доступа одной машины молча ложатся на другую, хотя сказано «не переносить», — или пропадают,
хотя сказано «перенести»; клиент, забывший о выборе, переносит чужой доступ без вопроса; «не переносить» обнуляет
счёт месяца линка; отказ принятия кода оставляет копию без настроек, а слот — прежнему устройству.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.slots.join import _rec
from awgbot.proto.errors import ApiError
from tests5.kit import refused

from ._make import Session, code_for, first_of

TRAFFIC = {"month": "2026-12", "rx": 700, "tx": 300}
BLOCK = {"v": 1, "hash": "0123456789abcdef", "at": "2026-12-01T10:00:00+03:00", "got": "2026-12-01T10:00:01+03:00",
         "agent": "5.0.0", "dev": "DEV", "items": {"fw": {"SSH_FILTER": "1"}}, "traffic": TRAFFIC}


def _ctx(w):
    return w.built.api._ctx


def _keep(w, n=1):
    return _ctx(w).store.state.obj("gwkeep", n)


def _with_block(w, block=BLOCK, n=1):
    w.slot(n)
    ctx = _ctx(w)
    with ctx.store.tx():
        ctx.store.state.put_json("gwkeep", dict(block), n)


def _issue(w, kind, slot, device=None, **kw):
    """Команда мимо помощника стенда: выбор передаётся как есть (в том числе не передаётся вовсе)."""
    if w.users.admin() is None:
        w.admin()
    with w.admin_acts():
        return w.slots.join_issue(kind, slot, device, **kw)


def _connected(w, **kw):
    j = w.issue(**kw).join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    return j, gw, eph


def _code(w, j, gw, eph):
    with w.acts():
        return w.slots.join_code(j.slot, j.id, code_for(gw, eph, j.id))


def _accepted(w, **kw):
    j, gw, eph = _connected(w, **kw)
    assert _code(w, j, gw, eph).result == "ok"
    return j


# ── выдача ───────────────────────────────────────────────────────────────────

def test_a_replacement_without_the_choice_is_refused_before_anything(w):
    _with_block(w)
    w.trail.clear()
    e = refused(_issue, w, "replace", 1, None)
    assert (e.name, e.data.get("path")) == ("invalid", "$.carry_keep")
    assert w.slots.joins() == [] and w.slots.join(1) is None, "заявка без выбора записана"
    assert w.trail.of("link.slot_join") == [], "линк тронут до выбора"


@pytest.mark.parametrize("carry", [True, False])
def test_the_choice_lives_in_the_join_of_a_replacement(w, carry):
    _with_block(w)
    j = w.issue("replace", 1, carry_keep=carry).join
    assert _rec.get(_ctx(w), 1)["carry_keep"] is carry
    assert w.slots.join(1).carry_keep is carry and j.carry_keep is carry


@pytest.mark.parametrize("kind", ["new", "same"])
def test_the_choice_is_not_read_beyond_a_replacement(w, kind):
    if kind == "same":
        _with_block(w)
    j = w.issue(kind, 1 if kind == "same" else None, carry_keep=False).join
    assert "carry_keep" not in _rec.get(_ctx(w), j.slot), "выбор записан заявке, где его нет"
    assert w.slots.join(j.slot).carry_keep is None


# ── верный код ───────────────────────────────────────────────────────────────

def test_not_carrying_leaves_only_the_month_count_after_the_code(w):
    _with_block(w)
    _accepted(w, kind="replace", slot=1, carry_keep=False)
    assert _keep(w) == {"traffic": TRAFFIC}, "настройки прежнего устройства остались либо счёт месяца пропал"
    k = w.slots.keep(1)
    assert (k.state, w.slots.keep_block(1)) == ("none", None)


def test_not_carrying_a_block_without_a_count_drops_the_key(w):
    _with_block(w, {k: v for k, v in BLOCK.items() if k != "traffic"})
    _accepted(w, kind="replace", slot=1, carry_keep=False)
    assert _keep(w) == {}


def test_carrying_keeps_the_block_whole(w):
    _with_block(w)
    _accepted(w, kind="replace", slot=1, carry_keep=True)
    assert _keep(w) == BLOCK


def test_a_join_of_an_older_build_without_the_choice_keeps_the_block(w):
    """Запись заявки без поля (выдана сборкой до выбора) — удаляет только явное «нет»."""
    _with_block(w)
    j, gw, eph = _connected(w, kind="replace", slot=1, carry_keep=False)
    ctx = _ctx(w)
    rec = _rec.get(ctx, 1)
    del rec["carry_keep"]
    _rec.put(ctx, 1, rec)
    assert _code(w, j, gw, eph).result == "ok"
    assert _keep(w) == BLOCK


def test_a_replacement_by_the_device_of_the_slot_itself_keeps_the_block(w):
    _with_block(w)
    _accepted(w, kind="replace", slot=1, device=w.slots.get(1).device, carry_keep=False)
    assert _keep(w) == BLOCK, "блок снят, хотя машина та же"


# ── сквозь замену: код, новые ключи, первая сессия нового устройства ─────────

def _keep_words(words):
    return [x for x in words if x.kind in ("keep_ok", "keep_none", "keep_back")]


@pytest.mark.parametrize("carry", [True, False])
def test_the_new_device_gets_what_the_choice_left_on_its_first_session(w, carry):
    """Замена целиком: верный код, согласие шлюза на ключи, переключение, обычная сессия нового устройства с
    `keep_new`. «Не переносить» — `keep_none` со счётом месяца, копия «нет»; «перенести» — `keep_back{device}` со
    счётом и настройками блока."""
    _with_block(w)
    j = w.issue("replace", 1, carry_keep=carry).join
    gw = w.gws[j.slot]
    s = Session(w, gw, j.slot)
    eph = first_of(s.send(gw.join_hello(j.id)), "join_eph")
    with w.acts():
        assert w.slots.join_code(1, j.id, code_for(gw, eph, j.id)).result == "ok"
    nxt = first_of(s.read(), "link_next")
    first_of(s.send(gw.word("link_ack", {"id": nxt.body["id"], "state": "ready"})), "link_go")
    assert w.due() == ["slots.rekey_commit"]
    got = _keep_words(Session(w, gw, 1).send(gw.hello(keep_new=True)))
    if carry:
        assert [(x.kind, x.body.get("why"), x.body.get("traffic"), x.body.get("items")) for x in got] == \
            [("keep_back", "device", TRAFFIC, BLOCK["items"])]
    else:
        assert [(x.kind, dict(x.body)) for x in got] == [("keep_none", {"traffic": TRAFFIC})]
        assert w.slots.keep(1).state == "none"


def test_a_failed_acceptance_keeps_the_block(w, monkeypatch):
    _with_block(w)
    j, gw, eph = _connected(w, kind="replace", slot=1, carry_keep=False)

    def boom(*_a, **_k):
        raise ApiError("failed", {"why": m.BOT, "bot": "refused"})

    monkeypatch.setattr(_ctx(w).parts.bot, "after_code", boom)
    e = refused(_code, w, j, gw, eph)
    assert (e.name, e.data.get("why")) == ("failed", m.BOT)
    assert _keep(w) == BLOCK, "настройки сняты транзакцией, которая откатилась"
