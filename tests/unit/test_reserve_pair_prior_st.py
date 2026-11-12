"""Что увидит второй сервер пары на выпуске 4.2.0 в урезанном слове `st`, которое
этот сервер шлёт стороне без новой формы канала (`id1`): тело собирает настоящая
сборка сервисов, разбирает и судит код тега v4.2.0 в отдельном интерпретаторе
(tests/priorkit.py).

4.2.0 узнаёт о втором сервере только из `st`. Цена ошибки: слово, которое его словарь
не примет, — разрыв сессии на каждом переподключении; направление, которое его
матрица сочтёт готовым, — переезд пользователей на сервер, который их данные не
прочтёт; журнал, который он включит, — события в никуда; `st`, называющий не его
пакет, — пакет снова на каждое `st`.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from awgbot import __version__ as version_mod
from awgbot.common import config, pairid1
from awgbot.domain.services.reserve import compat

from tests import priorkit
from tests.integration import _reserve_common as rc

pytestmark = pytest.mark.unit
rsv = rc.rsv
PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)
GEN, FP = 7, "DUMMY-fp-7"
STANDARD = Path(__file__).resolve().parents[1] / "wire" / "pair-prior-st.json"


@pytest.fixture(scope="module")
def prior(tmp_path_factory) -> priorkit.PriorPair:
    return priorkit.prior_or_skip(tmp_path_factory)


@pytest.fixture()
def trimmed(services, rsv, monkeypatch) -> dict:
    """`st` этого сервера (выпуск дерева, журнал и выход в Telegram через зону есть) после
    `st` второй стороны 4.2.0 и её пакета, принятого без записи."""
    monkeypatch.setattr(config, "INSTALLED_VERSION", str(version_mod.__version__))
    monkeypatch.setattr(compat, "caps", lambda: list(compat.CAPS) + list(compat.JOURNAL_CAPS) + [pairid1.TG_PATH])
    rc.pair_as_inviter(services, rsv)
    services.rsv_update("rsv_peer_state", caps=PRIOR, version="4.2.0")
    assert services.reserve_pkg_in_bare(GEN, FP) == ("pkg_ok", "")
    body = services.reserve_st_body()
    assert body["ready"] is False and "quo1" not in body["caps"], "условие теста: урезанная форма"
    return body


def test_the_prior_release_accepts_the_trimmed_st_and_keeps_the_numeric_admin(prior, trimmed):
    seen = prior.st(trimmed, sender=priorkit.INVITER)
    assert seen["accepted"], seen
    assert "admin_id" in seen["kept"] and type(trimmed["admin_id"]) is int


def test_both_directions_are_off_for_the_prior_release(prior, trimmed):
    seen = prior.st(trimmed, sender=priorkit.INVITER)
    assert (seen["out"]["ready"], seen["out"]["by"]) == (False, "peer_off"), seen["out"]
    assert (seen["in"]["ready"], seen["in"]["by"]) == (False, "peer_off"), seen["in"]


def test_no_package_format_and_no_hosting_would_be_common_even_if_ready(prior, trimmed):
    seen = prior.st(trimmed, sender=priorkit.INVITER)
    assert seen["pkg_common"] == "", seen["pkg_common"]
    assert seen["hosting_missing"] == ["zone1", "guest1", "quo1"], seen["hosting_missing"]
    assert not seen["out_if_ready"]["ready"] and not seen["in_if_ready"]["ready"], seen


def test_the_prior_release_does_not_turn_the_journal_on(prior, trimmed):
    seen = prior.st(trimmed, sender=priorkit.INVITER)
    assert seen["journal"] is False, seen["peer"]["caps"]
    assert "jrn" not in seen["kept"]


def test_no_quorum_line_reaches_the_prior_release(prior, trimmed):
    """Без поля `quo` у 4.2.0 линии кворума этого сервера нет: его кандидат о ней не
    поднимается, просить переезд у него некому (а открыть ему некуда — направление «к себе»
    не готово, предыдущий тест)."""
    seen = prior.st(trimmed, sender=priorkit.INVITER)
    assert not {"quo", "rfp", "exposed", "tg_pult"} & set(seen["kept"]), seen["kept"]


def test_after_pkg_ok_and_the_trimmed_st_the_prior_release_sends_its_package_no_more(prior, trimmed):
    assert trimmed["pkg"] == {"gen": GEN, "fp": FP}
    after = prior.pkg_after(gen=GEN, fp=FP, reply={"t": "pkg_ok", "gen": GEN, "fp": FP}, st_pkg=trimmed["pkg"])
    assert after == {"confirmed": [GEN, FP], "pending": False, "marked": False, "retry": False}, after


def test_the_prior_release_reads_the_wire_standard_of_the_trimmed_st(prior):
    rows = json.loads(STANDARD.read_text(encoding="utf-8"))["st"]
    many = prior.read([priorkit.req("st", {k: v for k, v in r["raw"].items() if k not in ("t", "seq", "ts")},
                                    sender=priorkit.INVITER) for r in rows])
    for row, seen in zip(rows, many):
        assert seen["accepted"], (row["raw"].get("in"), seen)
        assert not seen["out"]["ready"] and not seen["in"]["ready"] and seen["journal"] is False, seen


def test_the_capability_of_the_new_form_rides_the_trimmed_st_and_changes_nothing_for_the_prior_release(prior, trimmed):
    """`id1` в урезанном `st` — для стороны новой формы (не замыкать признак «без новой формы» сам на
    себя); прежний выпуск незнакомую возможность пропускает: слово принято, переезда нет."""
    assert trimmed["caps"][-1] == pairid1.CAP and len(trimmed["caps"]) <= pairid1.CAPS_MAX, trimmed["caps"]
    seen = prior.st(trimmed, sender=priorkit.INVITER)
    assert seen["accepted"] and pairid1.CAP in seen["peer"]["caps"], seen
    assert not seen["out"]["ready"] and not seen["in"]["ready"] and seen["journal"] is False, seen
    assert not seen["out_if_ready"]["ready"] and not seen["in_if_ready"]["ready"], seen
