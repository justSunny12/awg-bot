"""
Что прочтёт второй сервер пары на выпуске 4.2.0: слова канала пары, собранные
нынешним кодом сервера, разбирает словарь видов тега v4.2.0, а готовность
направлений считает его матрица — настоящим кодом тега в отдельном
интерпретаторе (tests/priorkit.py).

После обновления одного сервера второй какое-то время остаётся на 4.2.0.
Слово, которое его словарь не принимает, рвёт сессию пары на каждом
переподключении: пара «потеряла связь», кворум без голоса второго сервера,
переезд невозможен, пока его не обновят руками. Слово, по которому он сочтёт
направление готовым, когда новый сервер его пакет уже не прочтёт, — переезд
пользователей в никуда при первой же аварии.

Здесь закреплено поведение тега на нынешних словах и на урезанной форме `st`
для второй стороны без возможности новой формы канала (`awgbot/common/pairid1.py`).
"""
from __future__ import annotations

import pytest

from awgbot import __version__ as version_mod
from awgbot.common import config, idwire, pairid1
from awgbot.domain.services.reserve import compat

from tests import priorkit
from tests.integration import _reserve_common as rc
from tests.integration._reserve_common import ADMIN, Inviter

pytestmark = pytest.mark.unit
rsv = rc.rsv
VERSION = str(version_mod.__version__)
NEW_ADMIN = [{"p": idwire.PROVIDER, "s": "500"}]


@pytest.fixture(scope="module")
def prior(tmp_path_factory) -> priorkit.PriorPair:
    return priorkit.prior_or_skip(tmp_path_factory)


@pytest.fixture()
def now(rsv, monkeypatch):
    """Сервер AWG нынешнего дерева своим выпуском (стенд пары ставит 4.0.0)."""
    monkeypatch.setattr(config, "INSTALLED_VERSION", VERSION)
    return rsv


@pytest.fixture()
def st_now(services, now) -> dict:
    """Слово `st` нынешнего сервера после сопряжения — настоящей сборкой."""
    rc.pair_as_inviter(services, now)
    return services.reserve_st_body()


def _accepted(seen: dict, what: str) -> None:
    assert seen["accepted"], f"{priorkit.TAG} не принял {what}: {seen}"


def _trimmed(st: dict) -> dict:
    """Урезанная форма `st` для второй стороны без `id1`: из новой формы (описатель
    администратора, возможности новой формы с журналом и выходом в Telegram через
    зону) — возможности, не требующие новой схемы базы, без полей, которых ей не
    кладут, готовность выключена, номер администратора — числом."""
    new = {**st, **pairid1.st_admin(NEW_ADMIN),
           "caps": list(pairid1.CAPS) + [pairid1.JOURNAL, pairid1.TG_PATH]}
    out = {k: v for k, v in new.items() if k not in pairid1.BELOW_FLOOR_ST_DROPPED}
    out.update(caps=pairid1.prior_caps(new["caps"]), ready=False)
    return out


# ── нынешние слова ───────────────────────────────────────────────────────────

def test_the_prior_release_accepts_the_current_st_and_sees_the_side_it_describes(prior, st_now):
    """Нынешний `st` проходит словарь 4.2.0, и сторона, которую тег из него строит, —
    та, что сервер о себе говорит: выпуск, возможности, готовность, шлюз."""
    seen = prior.st(st_now, sender=priorkit.INVITER)
    _accepted(seen, "нынешний st")
    peer = seen["peer"]
    assert (peer["name"], peer["version"], peer["ready"], peer["gw"]) == ("Alpha", VERSION, True, True), peer
    assert peer["caps"] == compat.caps(), "возможности второй стороны тег прочёл не те, что названы"
    assert st_now["admin_id"] == ADMIN and "admin_id" in seen["kept"], seen


def test_the_prior_release_lets_its_users_go_to_the_newer_server_and_refuses_the_reverse(prior, st_now):
    """Матрица 4.2.0 на нынешнем `st`: «новый принимает старого» — пользователи тега к
    нынешнему серверу готовы, обратно — нет по выпуску. Это и закрывает урезанная
    форма: нынешний сервер после смены схемы базы прежний пакет уже не прочтёт."""
    seen = prior.st(st_now, sender=priorkit.INVITER)
    assert seen["out"] == {"ready": True, "by": "", "why": ""}, seen["out"]
    assert (seen["in"]["ready"], seen["in"]["by"]) == (False, "older"), seen["in"]
    assert seen["pkg_common"] and seen["hosting_missing"] == [], seen


def test_the_prior_release_ignores_the_floor_field_of_the_current_st(prior, st_now):
    """Поле линии совместимости, которого 4.2.0 не знает, тег пропускает молча."""
    assert "floor" in st_now, "условие теста: нынешний st называет свою линию"
    seen = prior.st(st_now, sender=priorkit.INVITER)
    _accepted(seen, "st с полем линии")
    assert seen["ignored"] == ["floor"], seen["ignored"]


def test_the_prior_release_accepts_the_current_hello_of_a_session(prior, services, st_now):
    body = {**services.reserve_hello_body(), "nonce": "DUMMYnonceDUMMYnonce"}
    seen = prior.word("hello", body, sender=priorkit.ACCEPTOR)
    _accepted(seen, "hello обычной сессии")
    assert seen["peer"]["version"] == VERSION and seen["peer"]["caps"] == compat.caps(), seen["peer"]


def test_the_prior_release_lets_the_current_acceptor_pair(prior, services, now):
    """`hello` сопряжения принявшего нынешнего выпуска: словарь принят, рубеж
    сопряжения пригласившего 4.2.0 (выпуск и кворум) пройден."""
    services.reserve_accept_go(Inviter().token, False)
    body = {**services.reserve_accept_hello_body(), "nonce": "DUMMYnonceDUMMYnonce"}
    assert body.get("pair"), "условие теста: hello с полями сопряжения"
    seen = prior.word("hello", body, sender=priorkit.ACCEPTOR)
    _accepted(seen, "hello сопряжения")
    assert seen["pair_gate"] == "ok", seen
    assert seen["ignored"] == ["floor"], seen["ignored"]


def test_the_prior_release_accepts_the_current_pair_eph(prior, services, now):
    _res, _acc, out = rc.invite_and_hello(services, now)
    seen = prior.word("pair_eph", out["body"], sender=priorkit.INVITER)
    _accepted(seen, "pair_eph пригласившего")
    assert seen["peer"]["version"] == VERSION and seen["peer"]["gw"] is True, seen["peer"]
    assert seen["ignored"] == ["floor"], seen["ignored"]


# ── чего тег не знает ────────────────────────────────────────────────────────

def test_an_unknown_field_in_st_is_dropped_silently_by_the_prior_release(prior, st_now):
    """Новое поле в `st` 4.2.0 отбрасывает, не разрывая сессию: поля добавлять можно."""
    seen = prior.st({**st_now, "zz_new": {"a": [1, 2]}, "zz_flag": True}, sender=priorkit.INVITER)
    _accepted(seen, "st с незнакомыми полями")
    assert {"zz_new", "zz_flag"} <= set(seen["ignored"]), seen["ignored"]


def test_unknown_capabilities_pass_the_prior_dictionary_and_are_only_names_to_it(prior, st_now):
    """Возможности `id1` и `pkg4` словарь 4.2.0 пропускает; матрица тега их не знает
    и по ним не судит — готовность решают его собственные имена."""
    seen = prior.st({**st_now, "caps": list(st_now["caps"]) + [pairid1.CAP, pairid1.PKG]}, sender=priorkit.INVITER)
    _accepted(seen, "st с незнакомыми возможностями")
    assert seen["peer"]["caps"][-2:] == [pairid1.CAP, pairid1.PKG], seen["peer"]["caps"]
    assert seen["out"]["ready"] is True, "незнакомые имена изменили суждение матрицы тега"


def test_a_capability_list_above_the_prior_ceiling_breaks_the_session(prior, st_now):
    """Перечень возможностей длиннее 16 словарь 4.2.0 отвергает — разрыв сессии на каждом
    переподключении; ровно 16 — принимает."""
    at = [f"c{i}" for i in range(pairid1.CAPS_MAX)]
    assert prior.st({**st_now, "caps": at}, sender=priorkit.INVITER)["accepted"], "16 возможностей отвергнуто"
    seen = prior.st({**st_now, "caps": at + ["c16"]}, sender=priorkit.INVITER)
    assert seen["rejected"] == {"field": "caps", "why": "cap"}, seen


def test_an_unknown_kind_is_skipped_by_the_prior_release_not_torn(prior):
    seen = prior.word("zz_new_word", {"x": 1}, sender=priorkit.INVITER)
    assert seen["unknown_kind"] and not seen["accepted"] and seen["rejected"] is None, seen


# ── урезанная форма для второй стороны без id1 ───────────────────────────────

def test_the_trimmed_st_is_accepted_by_the_prior_release(prior, st_now):
    """Урезанная форма проходит словарь 4.2.0: сессия цела, номер администратора доехал."""
    body = _trimmed(st_now)
    seen = prior.st(body, sender=priorkit.INVITER)
    _accepted(seen, "урезанную форму st")
    assert body["admin_id"] == 500 and "admin_id" in seen["kept"], (body.get("admin_id"), seen["kept"])
    assert not set(pairid1.BELOW_FLOOR_ST_DROPPED) & set(body), "условие теста: поля урезаны"


def test_the_trimmed_st_turns_both_directions_off_by_the_peer_readiness(prior, st_now):
    """На урезанной форме тег считает оба направления не готовыми и называет причиной
    выключенную готовность второй стороны — свою готовность он при этом держит."""
    seen = prior.st(_trimmed(st_now), sender=priorkit.INVITER)
    assert (seen["out"]["ready"], seen["out"]["by"]) == (False, "peer_off"), seen["out"]
    assert (seen["in"]["ready"], seen["in"]["by"]) == (False, "peer_off"), seen["in"]


def test_the_trimmed_st_stays_off_even_if_its_readiness_were_on(prior, st_now):
    """Следующий рубеж: без общего формата пакета и без возможностей приёма пользователей
    матрица тега направления не включит, даже если готовность второй стороны ошибочно
    придёт включённой."""
    seen = prior.st(_trimmed(st_now), sender=priorkit.INVITER)
    assert seen["pkg_common"] == "", seen["pkg_common"]
    assert seen["hosting_missing"] == ["zone1", "guest1", "quo1"], seen["hosting_missing"]
    assert not seen["out_if_ready"]["ready"] and not seen["in_if_ready"]["ready"], seen


# ── номер администратора ─────────────────────────────────────────────────────

@pytest.mark.parametrize("bad,why", [
    pytest.param(None, "missing", id="absent"),
    pytest.param("500", "type", id="string"),
    pytest.param(True, "type", id="bool"),
    pytest.param([{"p": idwire.PROVIDER, "s": "500"}], "type", id="descriptor"),
])
def test_st_without_a_numeric_admin_id_breaks_the_prior_session(prior, st_now, bad, why):
    """Без числового `admin_id` словарь 4.2.0 отвергает `st` целиком — сессия рвётся;
    поэтому номер основной привязки обязан ехать и в урезанной форме."""
    body = _trimmed(st_now)
    if bad is None:
        body.pop("admin_id")
    else:
        body["admin_id"] = bad
    seen = prior.st(body, sender=priorkit.INVITER)
    assert seen["rejected"] == {"field": "admin_id", "why": why}, seen
