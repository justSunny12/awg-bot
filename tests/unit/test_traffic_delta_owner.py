"""Unit: правило дельт счётчиков учёта через шлюзы — одно, у модуля трафика.

Учёт сервера (опрос), прежнее имя в `infra/rfacct` и эпизоды учёта через
резервный сервер считают дельту одной функцией: вторая копия правила
разошлась бы с первой при следующей правке (перезагрузка, сброс таблицы), и
объём через резерв посчитался бы иначе, чем месяц сервера.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from awgbot.agent.traffic import _rf, model
from awgbot.infra import rfacct

pytestmark = pytest.mark.unit

REPO = pathlib.Path(__file__).resolve().parents[2]
USERS = ("awgbot/agent/traffic/_rf.py", "awgbot/infra/rfacct.py", "awgbot/domain/services/reserve/rfpeer/offer.py")


def test_the_accounting_users_take_the_traffic_model_rule():
    assert _rf.delta is model.delta
    assert rfacct.delta is model.delta


@pytest.mark.parametrize("rel", USERS)
def test_no_user_keeps_its_own_copy(rel):
    tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
    own = [n.lineno for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
           and n.name == "delta"]
    assert not own, f"{rel}:{own[0]}: своя копия правила дельт"


def test_the_pair_episode_sums_with_the_same_rule():
    """Эпизод через резерв: накопленное плюс дельта по поколению — те же случаи, что у опроса."""
    from awgbot.domain.services.reserve.rfpeer.offer import ReserveRfOfferMixin
    total = ReserveRfOfferMixin._rf_peer_episode_sum
    ep = {"base": {"up": 100, "dn": 900, "gen": "boot:1"}, "acc": {"up": 5, "dn": 7}}
    assert total(ep, {"up": 150, "dn": 950, "gen": "boot:1"}) == (5 + 50, 7 + 50)
    assert total(ep, {"up": 30, "dn": 40, "gen": "boot:2"}) == (5 + 30, 7 + 40)
    assert total(ep, {"up": 30, "dn": 950, "gen": "boot:1"}) == (5 + 30, 7 + 50)
    assert total({"base": {}, "acc": {}}, {"up": 30, "dn": 40, "gen": "boot:1"}) == (0, 0)
