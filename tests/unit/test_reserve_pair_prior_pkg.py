"""Что сделает со своим пакетом второй сервер пары на 4.2.0, когда этот сервер
(он не прочтёт его пакет: у второй стороны нет новой формы канала) принял пакет
без записи, ответил `pkg_ok` и назвал его в своём `st` — настоящим кодом тега
v4.2.0 в отдельном интерпретаторе (tests/priorkit.py).

Цена ошибки: на `pkg_bad` 4.2.0 пересобирает пакет с отступом до пяти минут и
каждый раз оставляет у себя файл базы слияния, который снимает только `pkg_ok`;
`st`, называющий не тот пакет, — новая отметка пакета на каждом `st`.
"""
from __future__ import annotations

import pytest

from awgbot import __version__ as version_mod
from awgbot.common import config, pairid1

from tests import priorkit
from tests.integration import _reserve_common as rc

pytestmark = pytest.mark.unit
rsv = rc.rsv
PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)
GEN, FP = 12, "DUMMY-fp-12"


@pytest.fixture(scope="module")
def prior(tmp_path_factory) -> priorkit.PriorPair:
    return priorkit.prior_or_skip(tmp_path_factory)


@pytest.fixture()
def st_after_bare(services, rsv, monkeypatch) -> dict:
    """`st` нынешнего сервера после её пакета: вторая сторона — 4.2.0, пакет принят без записи."""
    monkeypatch.setattr(config, "INSTALLED_VERSION", str(version_mod.__version__))
    rc.pair_as_inviter(services, rsv)
    services.rsv_update("rsv_peer_state", caps=PRIOR, version="4.2.0")
    assert services.reserve_pkg_in_bare(GEN, FP) == ("pkg_ok", "")
    return services.reserve_st_body()


def test_the_prior_release_reads_the_st_that_names_its_bare_package(prior, st_after_bare):
    seen = prior.st(st_after_bare, sender=priorkit.INVITER)
    assert seen["accepted"], seen
    assert "pkg" in seen["kept"] and st_after_bare["pkg"] == {"gen": GEN, "fp": FP}


def test_after_pkg_ok_and_such_st_the_prior_release_does_not_send_the_package_again(prior, st_after_bare):
    after = prior.pkg_after(gen=GEN, fp=FP, reply={"t": "pkg_ok", "gen": GEN, "fp": FP}, st_pkg=st_after_bare["pkg"])
    assert after == {"confirmed": [GEN, FP], "pending": False, "marked": False, "retry": False}, after


def test_pkg_bad_would_keep_the_prior_release_resending(prior):
    """Почему не `pkg_bad`: пакет остаётся ждущим, повтор — после отступа."""
    after = prior.pkg_after(gen=GEN, fp=FP, reply={"t": "pkg_bad", "gen": GEN, "reason": "DUMMY"},
                            st_pkg={"gen": GEN - 1, "fp": "DUMMY-prev"})
    assert after["pending"] and after["retry"] and after["confirmed"][0] == GEN - 1, after


def test_an_st_naming_another_package_makes_the_prior_release_mark_it_again(prior):
    """Условие теста: обвязка видит отметку тега, когда `st` называет не его пакет."""
    after = prior.pkg_after(gen=GEN, fp=FP, reply={"t": "pkg_ok", "gen": GEN, "fp": FP},
                            st_pkg={"gen": GEN - 1, "fp": "DUMMY-prev"})
    assert after["marked"] and not after["retry"], after
