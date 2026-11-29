"""Ключи состояния восстановления против 4.2.0: правила реестра (`kernel.merging.rule`/`decide`) по каждому
сценарию корпуса дают ключи эталона, снятого кодом тега, с точностью до принятых отличий `corpus.ALLOWED`.

Цена ошибки: правило, разошедшееся с 4.2.0 молча, — на новом сервере чужая отметка или счётчик хоста, на том
же — настройка шлюза, которую человек уже поменял, вернулась из копии; принятое отличие, которого больше нет, —
перечень врёт о том, чем 5.0 отличается.
"""
from __future__ import annotations

import json
from typing import Any, cast

import pytest

from awgbot.agent.backups._plantypes import Plan, SlotPlan
from awgbot.agent.backups.merging import fates
from awgbot.agent.kernel import merging
from awgbot.agent.kernel.merging import DROP, TAKE, Merging
from awgbot.agent.kernel.wholedb import Ro
from awgbot.proto import owners
from tests5.fixtures.restore420 import corpus, scenarios

REG = owners.load()
TABLES = tuple(r.name for r in REG.of_kind("state"))
# копию настроек шлюза слота, текущего или встающего из копии, правило реестра выразить не может — её уточняет
# шаг владельца слотов (`offer`, `offer_from`, счётчики живой); здесь сверяется только то, что решает правило:
# слот снятый и слот, добавленный после копии
KEEP_PREFIX = "gwkeep_"
STEPPED_FATES = ("live", "copy")


def _table(key: str) -> str | None:
    """Таблица ключа в реестре текущего кода; аналога нет — `None` (такой ключ не сравнивается)."""
    found = [t for t in TABLES if REG.find_state(key, table=t) is not None]
    return found[0] if len(found) == 1 else None


def _state(side: scenarios.Side) -> dict[str, str] | None:
    """Ключи стороны так, как их кладёт сценарий тега; база не читается — `None`."""
    if side.unreadable:
        return None
    got = dict(side.state)
    got["db_line"] = side.line
    if side.phrase:
        got["backup_passphrase"] = side.phrase
    if side.removed:
        got["gw_removed"] = json.dumps([{"slot": n, "at": at} for n, at in side.removed])
    return got


def _merged(sc: scenarios.Scenario) -> tuple[dict[str, str], set[str]]:
    """Ключи результата по правилам реестра и ключи, которые уточняет шаг владельца."""
    same = sc.line == "same"
    copy, live = _state(sc.copy), _state(sc.live)
    assert copy is not None
    here, there = (live, copy) if same else (copy, live)
    assert here is not None
    plan = Plan(sc.line, slots=[SlotPlan(n, case) for n, case in sc.cases])
    m = Merging(same=same, other=None if there is None else cast(Ro, object()), fates=fates(plan),
                replaced=frozenset(), created_at=sc.created_at, copy={}, copy_db=cast(Ro, object()))
    second = there or {}
    phrase = any(v for k, v in second.items() if (t := _table(k)) is not None
                 and merging.rule(REG, t, k)[0] == "phrase")
    out: dict[str, str] = {}
    for key in sorted(set(here) | set(second)):
        table = _table(key)
        if table is None:
            continue
        verdict = merging.decide(*merging.rule(REG, table, key), m, phrase)
        got = None if verdict == DROP else second.get(key) if verdict == TAKE else here.get(key)
        if got is not None:
            out[key] = got
    got_fates = m.fates
    stepped = {k for k in set(here) | set(second)
               if k.startswith(KEEP_PREFIX) and got_fates.get(int(k[len(KEEP_PREFIX):])) in STEPPED_FATES}
    return out, stepped


def _diff(sc: scenarios.Scenario) -> list[tuple[str, Any, Any]]:
    want: dict[str, Any] = corpus.projection(sc.name)["state"]
    got, stepped = _merged(sc)
    keys = {k for k in set(want) | set(got) if _table(k) is not None and k not in stepped}
    return [(f"state/{k}", want.get(k, "<нет>"), got.get(k, "<нет>")) for k in sorted(keys)
            if want.get(k) != got.get(k)]


STATE_ALLOWED = tuple(a for a in corpus.ALLOWED if any(p.startswith("state/") for p in a.paths))


@pytest.mark.parametrize("name", corpus.names())
def test_the_rules_of_the_registry_give_the_keys_of_4_2_0_up_to_the_accepted(name):
    sc = scenarios.by_name(name)
    wrong = [f"{p}: 4.2.0 {a!r}, сейчас {b!r}" for p, a, b in _diff(sc)
             if not any(r.covers(name, p) for r in corpus.ALLOWED)]
    assert not wrong, "\n".join(wrong)


def test_each_accepted_difference_of_the_keys_is_seen_in_the_corpus():
    seen = {id(r) for sc in scenarios.SCENARIOS for p, _a, _b in _diff(sc)
            for r in STATE_ALLOWED if r.covers(sc.name, p)}
    dead = [r.reason for r in STATE_ALLOWED if id(r) not in seen]
    assert STATE_ALLOWED and not dead, f"принятые отличия ключей, которых корпус не видит: {dead}"


def test_the_host_facts_of_the_corpus_are_current_in_the_registry():
    """Корпус проверяет факты хоста только потому, что они в описании: каждый — ключ реестра с правилом
    `current`."""
    rules = {k: merging.rule(REG, t, k)[0] if (t := _table(k)) is not None else None for k in scenarios.HOST_FACTS}
    assert all(r == "current" for r in rules.values()), rules
