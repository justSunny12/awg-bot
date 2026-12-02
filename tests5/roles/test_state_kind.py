"""Вид ключей состояния владельцев, которых будят такты: каждый ключ — либо данные (поле `data` реестра), либо строка
перечня `state_counters.txt` с доводом, почему его запись тактам не повод проснуться.

Цена ошибки: новый ключ, который ждут такты соседей, записан счётчиком — его запись никого не будит, такт видит
перемену только своим периодом (или не видит вовсе); ключ «сказано» или замер каждого такта записан данными — шесть
тактов сервера просыпаются впустую. Ключ вне перечня и вне `data` — выбор не сделан.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.proto import owners

from ._make import assemble

LIST = Path(__file__).with_name("state_counters.txt")
ROLES = ("server", "gateway")


def _listed() -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for n, line in enumerate(LIST.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        head, _, why = line.partition(" — ")
        table, _, key = head.strip().partition(" ")
        assert table and key and " " not in key, f"{LIST.name}:{n}: строка не по форме «таблица ключ — довод»"
        assert why.strip(), f"{LIST.name}:{n}: {table} {key} — довода нет"
        assert (table, key) not in out, f"{LIST.name}:{n}: {table} {key} — строка второй раз"
        out[(table, key)] = why.strip()
    return out


def _woken(rig) -> set[str]:
    """Модули, чьи коммиты «данные» будят такты роли (такты с `wake_counters` будит и счётчик — им вид не важен)."""
    return {name for m in rig.assembled.modules for j in m.jobs if not j.wake_counters for name in j.wake}


def _keys_of(names: set[str]) -> list[owners.StateKey]:
    return [k for k in owners.load().state if k.owner and k.owner.removeprefix("agent.") in names]


@pytest.fixture(scope="module")
def woken(tmp_path_factory) -> dict[str, set[str]]:
    got: dict[str, set[str]] = {}
    for role in ROLES:
        with pytest.MonkeyPatch.context() as mp:
            got[role] = _woken(assemble(tmp_path_factory.mktemp(role), mp, role))
    return got


@pytest.mark.parametrize("role", ROLES)
def test_every_key_of_a_woken_owner_is_data_or_listed(woken, role):
    listed = _listed()
    missed = [f"{k.table} {k.form}" for k in _keys_of(woken[role]) if not k.data and (k.table, k.form) not in listed]
    assert not missed, ("ключи владельцев, которых будят такты, без выбора вида — в `data` реестра, если такт-подписчик "
                        f"ждёт их запись, иначе строкой {LIST.name} с доводом: {missed}")


def test_every_line_of_the_list_is_a_counter_of_a_woken_owner(woken):
    names = set().union(*woken.values())
    reg = owners.load()
    wrong = []
    for table, key in _listed():
        rec = reg.find_state(key, table=table) if "N" not in key and "*" not in key else next(
            (k for k in reg.state if k.table == table and k.form == key), None)
        if rec is None or rec.form != key:
            wrong.append(f"{table} {key}: такого ключа в реестре нет — строку убрать")
        elif rec.data:
            wrong.append(f"{table} {key}: ключ в `data` — строку убрать или ключ из `data` снять")
        elif not rec.owner or rec.owner.removeprefix("agent.") not in names:
            wrong.append(f"{table} {key}: владельца такты не будят — строку убрать")
    assert not wrong, wrong


def test_the_jobs_woken_by_gw_host_on_the_gateway(tmp_path, monkeypatch):
    rig = assemble(tmp_path, monkeypatch, "gateway")
    by_host = {j.name for m in rig.assembled.modules for j in m.jobs if "gw.host" in j.wake}
    assert "gw.channel.watch" in by_host, by_host
    assert "gw.mon.push" not in by_host, "снимок будит сам замер в конце — коммит фактов будил бы его дважды за такт"
