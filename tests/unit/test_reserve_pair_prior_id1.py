"""
Что прочтёт второй сервер пары на выпуске 4.2.0 из слов новой формы об
администраторе: поле `admin` слова `st` (описатель идентичности) и отказ
сопряжения стороне без новой формы канала пары. Настоящим кодом тега v4.2.0 в
отдельном интерпретаторе (tests/priorkit.py).

Цена ошибки: `st` с описателем, который тег не пропускает, рвёт сессию пары на
каждом переподключении; без числового `admin_id` рядом — тоже; отказ сопряжения
словом, которого тег не знает, — его администратор видит общее «отказал» и
просит новое приглашение, которое не поможет.
"""
from __future__ import annotations

import pytest

from awgbot import __version__ as version_mod
from awgbot.common import config, idwire
from awgbot.domain.services.reserve.pairing import PairPeerOld

from tests import priorkit
from tests.integration import _reserve_common as rc
from tests.integration._reserve_common import ADMIN

pytestmark = pytest.mark.unit
rsv = rc.rsv
VERSION = str(version_mod.__version__)
FOUR = [{"p": idwire.PROVIDER, "s": str(7000 + i), "h": f"admin_{i}"} for i in range(idwire.MAX)]


@pytest.fixture(scope="module")
def prior(tmp_path_factory) -> priorkit.PriorPair:
    return priorkit.prior_or_skip(tmp_path_factory)


@pytest.fixture()
def st_id1(services, rsv, monkeypatch) -> dict:
    """`st` нынешнего сервера второй стороне новой формы: с описателем администратора."""
    monkeypatch.setattr(config, "INSTALLED_VERSION", VERSION)
    rc.own_admin(services, int(ADMIN), handle="alpha_admin")
    rc.pair_as_inviter(services, rsv)
    body = services.reserve_st_body()
    assert body.get("admin") == rc.desc(ADMIN, handle="alpha_admin"), "условие теста: описатель в st"
    return body


def test_the_prior_release_takes_the_st_with_a_descriptor_and_keeps_the_numeric_admin(prior, st_id1):
    """Поле `admin` тег отбрасывает молча, число `admin_id` берёт: сессия цела, его
    обработчик видит основную привязку администратора."""
    seen = prior.st(st_id1, sender=priorkit.INVITER)
    assert seen["accepted"], seen
    assert "admin" in seen["ignored"] and "admin_id" in seen["kept"], seen
    assert st_id1["admin_id"] == ADMIN


@pytest.mark.parametrize("admin", [pytest.param([], id="empty"), pytest.param(FOUR, id="four"),
                                   pytest.param(FOUR + [{"p": idwire.PROVIDER, "s": "7999"}], id="five")])
def test_any_descriptor_value_is_dropped_by_the_prior_release_without_a_break(prior, st_id1, admin):
    seen = prior.st({**st_id1, "admin": admin}, sender=priorkit.INVITER)
    assert seen["accepted"] and "admin" in seen["ignored"], seen


def test_the_refusal_to_a_side_without_the_new_form_is_known_to_the_prior_release(prior, services, rsv):
    """Слово отказа сопряжения, которым пригласивший отвечает принявшему без новой
    формы, — то, что тег знает: он закрывает попытку и называет причину своими словами
    (совет обновиться), а не общее «отказал»."""
    res = services.reserve_invite_issue()
    acc = rc.Acceptor(res["state"]["id"])
    out = services.reserve_pair_hello(acc.hello(caps=[c for c in rc.compat.CAPS if c != "id1"]))
    assert (out["ok"], out["why"]) == (False, PairPeerOld.reason), out
    seen = prior.word("pair_refused", {"reason": out["why"]}, sender=priorkit.INVITER)
    assert seen["accepted"], seen
    assert seen["refusal"]["known"], seen["refusal"]
