"""Договор `gw.join` как данные: правило операций сопряжения, секрет токена, окно «установлен», реестр, слова.

Цена ошибки: `awg-bot join` закрыт терминалу, пока администратора нет, — шлюз не подключить командой вовсе; открыт
чату или ключу API — чужой подключает шлюз к своему серверу; токен без пометки секрета — закрытый ключ линка в
журнале и в `ps`; «установлен» без окна — давно работающий шлюз объявляется новым после каждого рестарта.
"""
from __future__ import annotations

import dataclasses
import tomllib
import typing
from pathlib import Path
from typing import get_args

from awgbot.agent.access.model import ADMINS, TERMINAL, table
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.join import model as join_model
from awgbot.agent.wire.gwchan import kinds
from awgbot.proto.ops import kind_of, ops_of
from awgbot.proto.types import Hidden, Max, Min
from tests5.kit.events import shipped

ROOT = Path(__file__).resolve().parents[3]
OPS = {"begin": "act", "progress": "read", "phase": "read", "fresh_uplink": "read", "doc_applied": "act",
       "first_start": "read"}


def test_six_operations_with_their_kinds():
    ops = ops_of(join_api.Api, "gw.join")
    assert {n: kind_of(f) for n, f in ops.items()} == OPS
    assert join_api.SERVED == {"gateway": frozenset(OPS)}


def test_the_pairing_operations_are_open_to_the_terminal_while_nobody_is_admin():
    rules = table({"gwjoin": join_api.Api})
    for name in ("begin", "progress"):
        r = rules[f"gwjoin.{name}"]
        assert (r.roles, r.via, r.unclaimed, r.anyone) == (ADMINS, TERMINAL, True, False), name
    for name in ("phase", "fresh_uplink", "doc_applied", "first_start"):
        r = rules[f"gwjoin.{name}"]
        assert not r.roles and not r.anyone and not r.unclaimed, f"{name} открыта с провода"


def test_begin_goes_to_the_host_and_the_token_is_a_hidden_secret():
    ops = ops_of(join_api.Api, "gw.join")
    assert getattr(ops["begin"], "__op_time__", "") == "script"
    meta = typing.get_args(join_model.Token)[1:]
    assert any(isinstance(x, Hidden) for x in meta), "токен подключения не помечен секретом"
    assert any(isinstance(x, Min) and x.n == 16 for x in meta) and any(isinstance(x, Max) and x.n == 2048
                                                                          for x in meta)


def test_terms_and_codes_are_the_contract_ones():
    m = join_model
    assert (m.INSTALLED_WINDOW_S, m.SETTINGS) == (3600, ())
    assert set(get_args(m.Phase)) == {"pairing", "accepted", "keyed", "linked", "refused", "done"}
    assert (m.OPEN, m.BARE, m.CONFIRMED) == (("pairing", "accepted", "keyed", "linked"), ("pairing", "accepted", "keyed"),
                                         ("accepted", "keyed", "linked"))
    assert m.JOINED == ("accepted", "keyed", "linked", "done")
    assert m.INSTALL_RETRY_S == 60
    assert set(get_args(m.JoinWhy)) == {"", "expired", "refused", "version", "link", "plumbing"}, \
        "кривой токен — отказ invalid{why: token}, а не причина хода"


def test_the_progress_carries_the_number_of_the_pairing_without_a_default():
    """Терминал отличает «эта же команда уже идёт» от «шлюз подключён другой командой» только по номеру."""
    f = {x.name: x for x in dataclasses.fields(join_model.Progress)}["id"]
    assert f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
    hints = typing.get_type_hints(join_model.Progress, include_extras=True)
    meta = typing.get_args(hints["id"])
    assert meta[0] is str and any(isinstance(x, Max) and x.n == 16 for x in meta[1:])
    assert not any(isinstance(x, Hidden) for x in meta[1:]), "номер сопряжения — не секрет"


def test_the_record_of_the_pairing_is_a_secret_and_out_of_backups():
    rec = tomllib.loads((ROOT / "awgbot" / "proto" / "owners.toml").read_text(encoding="utf-8"))["state"]["st_gw_join"]
    assert rec["owner"] == "agent.gw.join"
    assert set(rec["keys"]) == {"join", "first_start", "installed_sent"} and set(rec["secret"]) == {"join"}
    assert rec["backup"] == "out"


def test_the_module_owns_no_events():
    """Человек у терминала читает ход; ход в чате бота сервера — события области «слоты»."""
    cat = shipped()
    assert [n for n in cat.names() if cat.owner(n) == "agent.gw.join"] == []


def test_the_pairing_words_and_hello_fields():
    assert {k for k, w in kinds.WORDS.items() if w.family == "join"} == {
        "join_eph", "join_ok", "join_wrong", "join_refused", "join_done", "join_done_ok", "installed"}
    assert {"join", "eph", "host"} <= set(get_args(kinds.HelloPart))
    assert kinds.JOIN_WHY == ("gone", "bad", "sessions", "code", "cancel", "expired")
