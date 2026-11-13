"""Администратор второго сервера описателем идентичности (новая форма канала пары, `id1`):
конверты сопряжения, поле `admin` слова `st`, приём и роль.

- `pair_ok`/`pair_admin` называют администратора описателем: пустой, одна и четыре
  привязки принимаются, пять и лишнее поле — отказ конверта;
- `st` второй стороне новой формы несёт свой описатель и всегда — число `admin_id`;
  стороне прежней формы и стороне, чьи возможности ещё не названы, — только число;
- приём: роль — ровно по описателю; одинаковый описатель — ничего; пустой — без смены;
  не по форме — как без поля (прежний путь по числу), сессия цела; аккаунты описателя у
  разных людей здесь — ничего, одно уведомление на значение;
- запись прежнего вида (только номер) дочитывается без «сменился»;
- сопряжение со стороной без новой формы: пригласивший отказывает словом «выпуск ниже
  нужного» (приглашение живо), принявший не показывает кода.

Цена ошибки: описатель, ставший разрывом сессии, — пара без связи; «сменился» на каждом
`st` — администратор перестаёт верить уведомлениям; роль у прежнего аккаунта — посторонний
читает экран резерва; описатель, склеивший двух людей, — роль у чужого.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.common import idwire
from awgbot.domain.services.reserve.pairing import PairPeerOld
from awgbot.domain.services.types import ServiceError
from awgbot.proto import events as ev
from awgbot.util import joinsas, pairproto
from tests import eventkit
from tests import botagent
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import ADMIN, ADDR_B, PEER_ADMIN, Inviter

pytestmark = pytest.mark.integration
rsv = rc.rsv
followed_cache = botagent.followed_cache
OLD_CAPS = [c for c in rc.compat.CAPS if c != "id1"]


@pytest.fixture()
def paired(services, rsv):
    rc.pair_as_inviter(services, rsv)
    return rsv


def _subjects(services) -> list[str]:
    got = services.agent.identity.peer_admin()
    return [] if got is None else [b.subject for b in got.bindings if b.provider == "telegram"]


def _st(services, **over) -> list:
    """`st` второй стороны новой формы, прошедший словарь канала пары; ответ — что сказано
    этим шагом: уведомления прежнего пути и события очереди."""
    body = pairproto.check(pairproto.PAIR_PROTO, "st", rm.peer_st(**over), pairproto.INVITER)
    eventkit.take(services)                               # выпущенное до шага — не его
    notes = services.reserve_st_in(body)
    return list(notes) + eventkit.take(services)


def _of(items, kind: str) -> list:
    """Сказанное события `kind` — уведомления и события очереди."""
    return [n for n in items if getattr(n, "kind", "") == kind]


def _roles(items, kind: str) -> list[str]:
    """Кому сказано событие `kind` очередью — роли адресатов по порядку."""
    return [n.role for n in _of(items, kind)]


# ── конверты сопряжения ─────────────────────────────────────────────────────

def _acceptor_at_code(services, inv: Inviter) -> None:
    services.reserve_accept_go(inv.token, True)
    services.reserve_accept_eph_in(inv.eph_reply(services.reserve_accept_hello_body()))


@pytest.mark.parametrize("admin", [pytest.param([], id="empty"), pytest.param(rc.desc(PEER_ADMIN), id="one"),
                                   pytest.param(rc.desc(PEER_ADMIN, 7001, 7002, 7003, handle="beta_admin"),
                                                id="four")])
def test_the_inviters_envelope_names_the_admin_by_a_descriptor(services, rsv, admin):
    inv = Inviter()
    _acceptor_at_code(services, inv)
    services.reserve_accept_ok_in({"sealed": inv.ok_body(admin=admin)["sealed"]})
    services.reserve_accept_commit()
    assert services.reserve_paired()
    assert _subjects(services) == idwire.subjects(admin)
    rec = services.rsv_get("rsv_peer_admin")
    assert rec.get("admin_id") == (int(admin[0]["s"]) if admin else 0)
    assert (rec.get("print") == idwire.descriptor_print(admin)) is bool(admin)


@pytest.mark.parametrize("over", [
    pytest.param({"admin": rc.desc(*range(7000, 7005))}, id="five"),
    pytest.param({"admin_id": PEER_ADMIN}, id="extra-field"),
    pytest.param({"admin": [{"p": "telegram", "s": "7000", "x": "1"}]}, id="extra-in-entry"),
])
def test_an_inviters_envelope_out_of_form_writes_nothing(services, rsv, over):
    inv = Inviter()
    _acceptor_at_code(services, inv)
    with pytest.raises(ServiceError):
        services.reserve_accept_ok_in({"sealed": inv.ok_body(**over)["sealed"]})
    assert not services.reserve_paired() and "--set-peer" not in rsv.modes


@pytest.mark.parametrize("admin", [pytest.param([], id="empty"), pytest.param(rc.desc(PEER_ADMIN), id="one"),
                                   pytest.param(rc.desc(PEER_ADMIN, 7001, 7002, 7003), id="four")])
def test_the_acceptors_envelope_names_the_admin_by_a_descriptor(services, rsv, admin):
    _res, acc, _ = rc.invite_and_hello(services, rsv)
    services.reserve_pair_code(joinsas.show(acc.code))
    services.reserve_pair_ok_body()
    services.reserve_pair_admin_in({"sealed": joinsas.seal(acc.kp, {"admin": admin, "self_host": ADDR_B})})
    assert services.reserve_paired() and _subjects(services) == idwire.subjects(admin)


@pytest.mark.parametrize("box", [
    pytest.param({"admin": rc.desc(*range(7000, 7005)), "self_host": ADDR_B}, id="five"),
    pytest.param({"admin": rc.desc(PEER_ADMIN), "self_host": ADDR_B, "admin_id": PEER_ADMIN}, id="extra-field"),
    pytest.param({"admin_id": PEER_ADMIN, "self_host": ADDR_B}, id="number-form"),
])
def test_an_acceptors_envelope_out_of_form_changes_no_keys(services, rsv, box):
    _res, acc, _ = rc.invite_and_hello(services, rsv)
    services.reserve_pair_code(joinsas.show(acc.code))
    services.reserve_pair_ok_body()
    with pytest.raises(ValueError):
        services.reserve_pair_admin_in({"sealed": joinsas.seal(acc.kp, box)})
    assert not services.reserve_paired() and "--rekey-commit" not in rsv.modes


def test_four_bindings_with_long_names_fit_the_sealed_field(services, rsv):
    rc.own_admin(services, 1000000000000000001, 1000000000000000002, 1000000000000000003, 1000000000000000004,
                 handle="h" * 32)
    _res, acc, _ = rc.invite_and_hello(services, rsv)
    services.reserve_pair_code(joinsas.show(acc.code))
    ok = services.reserve_pair_ok_body()
    pairproto.check(pairproto.PAIR_PROTO, "pair_ok", ok, pairproto.INVITER)
    assert len(joinsas.unseal(acc.kp, ok["sealed"])["admin"]) == idwire.MAX


# ── свой описатель в st ──────────────────────────────────────────────────────

def test_my_st_names_my_admin_by_a_descriptor_and_by_the_number(services, paired):
    mine = rc.own_admin(services, int(ADMIN), 7101)
    body = services.reserve_st_body()
    pairproto.check(pairproto.PAIR_PROTO, "st", body, pairproto.INVITER)
    assert body["admin"] == mine and body["admin_id"] == ADMIN


def test_a_name_out_of_the_descriptor_form_goes_without_it(services, paired):
    rc.own_admin(services, int(ADMIN), handle="not-a-handle")
    assert services.reserve_st_body()["admin"] == rc.desc(ADMIN)


@pytest.mark.parametrize("caps", [pytest.param(OLD_CAPS, id="prior-form"), pytest.param([], id="not-named-yet")])
def test_a_side_not_known_to_speak_the_new_form_gets_only_the_number(services, paired, caps):
    rc.own_admin(services)
    services.rsv_update("rsv_peer_state", caps=caps)
    body = services.reserve_st_body()
    assert "admin" not in body and body["admin_id"] == ADMIN


def test_without_an_admin_here_the_field_is_not_sent(services, paired):
    assert services.agent.identity.admin() is None, "условие теста: администратора в идентичности нет"
    body = services.reserve_st_body()
    assert "admin" not in body and body["admin_id"] == ADMIN


# ── приём st ─────────────────────────────────────────────────────────────────

def test_after_pairing_the_role_is_the_descriptor_and_the_same_st_changes_nothing(services, paired):
    assert _subjects(services) == [str(PEER_ADMIN)]
    assert services.rsv_get("rsv_peer_admin")["print"] == idwire.descriptor_print(rc.PEER_DESC)
    assert _st(services, admin=rc.PEER_DESC) == [] and _subjects(services) == [str(PEER_ADMIN)]


def test_the_bindings_follow_the_descriptor_and_each_change_is_told_once(services, paired, followed_cache):
    seen = followed_cache
    seen.put(777, "client", None)
    notes = _st(services, admin=rc.desc(PEER_ADMIN, 7201))                         # добавлен второй — тот же человек
    assert _subjects(services) == [str(PEER_ADMIN), "7201"]
    assert seen.get(777) is None, "кэш доступа не сброшен"
    assert not _of(notes, ev.evt_reservePair_admin_changed)
    assert not _of(_st(services, admin=rc.desc(PEER_ADMIN, 7201)), ev.evt_reservePair_admin_changed)
    notes = _st(services, admin=rc.desc(7202, 7201))                                # основная другая — сменился
    assert _subjects(services) == ["7201", "7202"] and _roles(notes, ev.evt_reservePair_admin_changed) == ["admin"]
    notes = _st(services, admin=rc.desc(7202))                                      # снят второй — тот же человек
    assert _subjects(services) == ["7202"] and not _of(notes, ev.evt_reservePair_admin_changed)
    assert not services.reserve_is_peer_admin(PEER_ADMIN) and not services.reserve_is_peer_admin(7201)
    assert services.reserve_peer_admin_id() == 7202
    assert services.rsv_get("rsv_peer_admin")["opened"] is False


def test_a_changed_main_binding_is_the_number_the_data_layer_gives(services, paired):
    _st(services, admin=rc.desc(7203, PEER_ADMIN))
    assert services.reserve_peer_admin_id() == 7203 and services.rsv_get("rsv_peer_admin")["admin_id"] == 7203


def test_the_second_binding_is_the_peer_admin_as_the_first(services, paired):
    _st(services, admin=rc.desc(PEER_ADMIN, 7204))
    assert services.reserve_is_peer_admin(PEER_ADMIN) and services.reserve_is_peer_admin(7204)
    assert services.reserve_code_sender_ok(7204) and not services.reserve_is_peer_admin(7205)


def test_with_a_descriptor_the_number_of_the_side_is_not_read(services, paired):
    notes = _st(services, admin=rc.PEER_DESC, admin_id=555)
    assert _subjects(services) == [str(PEER_ADMIN)] and not services.reserve_is_peer_admin(555)
    assert not _of(notes, ev.evt_reservePair_admin_changed)


def test_an_empty_descriptor_changes_nothing(services, paired):
    before = services.rsv_get("rsv_peer_admin")
    notes = _st(services, admin=[], admin_id=0)
    assert not _of(notes, ev.evt_reservePair_admin_changed)
    assert _subjects(services) == [str(PEER_ADMIN)] and services.rsv_get("rsv_peer_admin") == before


@pytest.mark.parametrize("bad", [pytest.param(rc.desc(*range(7300, 7305)), id="five"),
                                 pytest.param([{"p": "telegram", "s": "x"}], id="subject"),
                                 pytest.param([{"p": "telegram", "s": "7300"}, {"p": "telegram", "s": "7300"}],
                                              id="duplicate")])
def test_a_descriptor_out_of_form_is_as_absent_and_logged_once(services, paired, caplog, bad):
    with caplog.at_level(logging.WARNING, logger="awgbot.services"):
        _st(services, admin=bad, admin_id=556)
        _st(services, admin=bad, admin_id=556)
    assert services.reserve_peer_admin_id() == 556, "прежний путь по числу не сработал"
    told = [r for r in caplog.records if "не по форме" in r.getMessage()]
    assert len(told) == 1, [r.getMessage() for r in caplog.records]


def test_a_side_of_the_prior_form_is_read_by_the_number_even_with_the_field(services, paired):
    _st(services, caps=OLD_CAPS, admin=rc.desc(7301), admin_id=557)
    assert services.reserve_peer_admin_id() == 557 and _subjects(services) == ["557"]


def test_a_binding_of_a_user_here_gives_him_the_role_and_keeps_his_own(services, paired, make_active_client):
    user = make_active_client(name="Совпал", tg_id=7401)
    _st(services, admin=rc.desc(7401, 7402))
    assert _subjects(services) == ["7401"], "слово пары дописало аккаунт пользователю"
    assert services.agent.identity.of_binding("telegram", "7402") is None
    _st(services, admin=rc.desc(7402))
    assert _subjects(services) == ["7402"] and services.db.get_client_by_tg(7401).id == user.id
    assert services.agent.identity.of_binding("telegram", "7401").roles == [], "роль у пользователя, которого не называют"


def test_bindings_of_two_people_here_change_nothing_and_are_told_once_per_value(services, paired, make_active_client,
                                                                                 caplog):
    make_active_client(name="Первый", tg_id=7501)
    make_active_client(name="Второй", tg_id=7502)
    before = services.rsv_get("rsv_peer_admin")
    with caplog.at_level(logging.WARNING, logger="awgbot.services"):
        notes = _st(services, admin=rc.desc(7501, 7502))
        again = _st(services, admin=rc.desc(7501, 7502))
    assert _roles(notes, ev.evt_reservePair_admin_clash) == ["admin"] and not again
    assert not _of(notes, ev.evt_reservePair_admin_changed)
    assert _subjects(services) == [str(PEER_ADMIN)] and services.reserve_is_peer_admin(PEER_ADMIN)
    assert {k: v for k, v in services.rsv_get("rsv_peer_admin").items() if k != "clash"} == before
    assert len([r for r in caplog.records if "не применён" in r.getMessage()]) == 1
    other = _st(services, admin=rc.desc(7502, 7501, 7503))
    assert len(_of(other, ev.evt_reservePair_admin_clash)) == 1, "новое значение описателя — без слова"


def test_the_clash_resolved_here_applies_at_the_next_st(services, paired, make_active_client):
    make_active_client(name="Первый", tg_id=7511)
    second = make_active_client(name="Второй", tg_id=7512)
    _st(services, admin=rc.desc(7511, 7512))
    services.delete_client_with_devices(second.id)
    notes = _st(services, admin=rc.desc(7511, 7512))
    assert _subjects(services) == ["7511"] and _of(notes, ev.evt_reservePair_admin_changed)
    assert services.agent.identity.of_binding("telegram", "7512") is None, "аккаунт заведён рядом с пользователем"


# ── запись прежнего вида ─────────────────────────────────────────────────────

def test_a_record_of_the_prior_form_gets_the_descriptor_without_a_change(services, rsv):
    rc.pair_row(services)
    services.rsv_put("rsv_peer_admin", {"admin_id": PEER_ADMIN, "opened": True, "bound_at": "2026-11-01T00:00:00+03:00"})
    notes = _st(services, admin=rc.desc(PEER_ADMIN, 7601))
    rec = services.rsv_get("rsv_peer_admin")
    assert not _of(notes, ev.evt_reservePair_admin_changed), notes
    assert rec["opened"] is True and rec["print"] == idwire.descriptor_print(rc.desc(PEER_ADMIN, 7601))
    assert sorted(_subjects(services)) == [str(PEER_ADMIN), "7601"]


def test_a_record_of_the_prior_form_with_another_number_is_a_change(services, rsv):
    rc.pair_row(services)
    services.rsv_put("rsv_peer_admin", {"admin_id": PEER_ADMIN, "opened": True})
    notes = _st(services, admin=rc.desc(7602))
    assert len(_of(notes, ev.evt_reservePair_admin_changed)) == 1
    assert services.rsv_get("rsv_peer_admin")["opened"] is False and _subjects(services) == ["7602"]


# ── один человек — администратор обоих серверов ──────────────────────────────

def test_naming_the_admin_here_anew_keeps_the_admin_of_the_other_server(services, paired):
    rc.own_admin(services, int(ADMIN), 7701)
    _st(services, admin=rc.desc(7701))
    assert services.reserve_peer_admin_id() == 7701, "условие теста: администратор второго — аккаунт этого"
    # пока аккаунт — администратора здесь, это один человек на обоих серверах: роли у аккаунта нет
    assert services.reserve_self_peer_admin() and not services.reserve_is_peer_admin(7701)
    from awgbot.agent.identity.model import BindingRef
    services.agent.identity.admin_put([BindingRef(provider="telegram", subject=str(ADMIN), label="", handle="")])
    assert services.reserve_peer_admin_id() == 7701 and _subjects(services) == ["7701"]
    assert services.reserve_is_peer_admin(7701), "замена администратора этого сервера сняла администратора второго"
    assert not services.reserve_self_peer_admin(), "аккаунт снят с администратора здесь — это уже другой человек"


# ── сопряжение со стороной без новой формы ───────────────────────────────────

def test_the_inviter_refuses_an_acceptor_without_the_new_form_and_keeps_the_invitation(services, rsv):
    res = services.reserve_invite_issue()
    acc = rc.Acceptor(res["state"]["id"])
    out = services.reserve_pair_hello(acc.hello(caps=OLD_CAPS))
    assert (out["ok"], out["why"]) == (False, PairPeerOld.reason)
    st = services.reserve_invite()
    assert st.get("id") == res["state"]["id"] and st.get("old_peer_version"), "приглашение закрыто или без причины"


def test_the_acceptor_shows_no_code_to_an_inviter_without_the_new_form(services, rsv):
    inv = Inviter()
    services.reserve_accept_go(inv.token, True)
    with pytest.raises(PairPeerOld) as e:
        services.reserve_accept_eph_in(inv.eph_reply(services.reserve_accept_hello_body(), caps=OLD_CAPS))
    assert e.value.reason == "old" and str(e.value)
    assert services.reserve_pair_live_code() == "" and services.reserve_invite().get("state") == "waiting"
    services.reserve_accept_abort(e.value.reason)
    assert not services.reserve_invite().get("id") and not services.reserve_paired()
