"""Снятие пары: ограждение кворума, слово `gone` посреди переезда, остатки прошлой пары.

- снятие пары, пока сервер лишён кворума (журнал: держатель `self` с ролью `follower`), —
  кнопкой, словом второй стороны или как неподтверждённой — снимает и ограждение: решения снова
  пишутся, новая пара записывается; сервер, запертый так прежде (пары нет, журнал огорожен),
  лечат старт процесса и такт кворума без пары;
- память кворума о паре (ограждение и его начало, машина аварийного возврата, слепота своего
  зонда, последнее состояние приёма, слово `qstate`) уходит вместе с парой;
- `gone` второй стороны посреди переезда — её пользователи здесь или мои у неё — пару не снимает;
  без переезда — снимает, как прежде;
- имя своего бота сменилось (новый токен) — отметки «администратор второго сервера открыл бот»
  прочь; то же имя — остаются; имя не прочитано — ничего;
- повторная вставка того же приглашения после перезапуска принявшего — новое принятие, а не отказ;
  пока сопряжение живо в памяти — отказ, как прежде;
- момент первой неудачи обновления анонсов Telegram прошлой пары уходит с парой.

Цена ошибки: сервер после «Удалить резерв» без права записи навсегда — ни профиля, ни
устройства, ни новой пары; пара снята половиной посреди переезда — пользователи без автомата
и без возврата; тревоги кворума и запрос аварийного кода «сказаны» боту, которого администратор
второго сервера не открывал; ложная причина отказа при повторе приглашения; ложный застой
анонсов у свежей пары.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.reserve.pair import invite as invite_agent
from awgbot.agent.reserve.quorum.probes import QUORUM_PAIR_MEM
from awgbot.common import config
from awgbot.domain.services.reserve import tgpool as tgpool_mod
from awgbot.domain.services.types import ServiceError
from awgbot.proto import events as ev
from awgbot.util import timeutil

from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import Inviter
from tests.integration.test_reserve_quorum_fence import _Q, _fence, _lead

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

DECISION = ("move_notified", "2026-11-13T00:00:00+03:00")    # ключ-решение: запрет журнала его отвергает


def _write_err(svc) -> str | None:
    try:
        svc.db.set_state(*DECISION)
    except Exception as e:                                 # noqa: BLE001
        return f"{type(e).__name__}: {e}"
    return None


def _fenced(mv, monkeypatch) -> _Q:
    q = _Q(mv.svc, monkeypatch)
    _lead(q)
    _fence(q)
    assert q.meta()[:2] == ("self", "follower") and q.s.reserve_quorum_fenced(), "подготовка: не огорожен"
    return q


def _unpair_unconfirmed(svc) -> None:
    old = timeutil.to_iso(timeutil.shift(timeutil.now(), -86400))
    svc.rsv_update("rsv_peer_state", confirmed=False, linked_at=old)
    svc.reserve_pair_confirm_tick()


_WAYS = {
    "button": lambda svc: svc.reserve_unpair("user"),
    "gone": lambda svc: svc.reserve_peer_gone(),
    "unconfirmed": _unpair_unconfirmed,
}


# ── снятие пары под ограждением ─────────────────────────────────────────────

@pytest.mark.parametrize("way", sorted(_WAYS))
def test_unpairing_while_fenced_lifts_the_fence(mv, monkeypatch, way):
    q = _fenced(mv, monkeypatch)
    svc = q.s
    _WAYS[way](svc)
    assert not svc.reserve_paired(), f"подготовка: пара не снята ({way})"
    for _ in range(5):                                    # такты без пары
        q.advance(30)
        svc.quorum_tick()
    meta = svc.db.jrn_meta()
    left = {"jrn": (meta["holder"], meta["role"]), "fenced": svc.reserve_quorum_fenced(),
            "barred": svc.reserve_quorum_barred(), "write": _write_err(svc)}
    assert left == {"jrn": ("self", "holder"), "fenced": False, "barred": False, "write": None}, \
        f"пары нет, а сервер огорожен: {left}"


def test_after_unpairing_while_fenced_a_restart_keeps_the_write(mv, monkeypatch):
    q = _fenced(mv, monkeypatch)
    svc = q.s
    svc.reserve_unpair("user")
    for k in [k for k in list(svc.__dict__) if k.startswith(("_quo_", "_rsv_q"))]:
        svc.__dict__.pop(k, None)                         # память процесса — заново
    svc.reserve_session_reset()
    svc.reserve_quorum_leader_start()
    svc.reserve_epoch_sync()
    svc.quorum_tick()
    assert _write_err(svc) is None and not svc.reserve_quorum_barred(), svc.db.jrn_meta()


def test_a_new_pair_is_recorded_after_unpairing_while_fenced(mv, monkeypatch):
    q = _fenced(mv, monkeypatch)
    svc = q.s
    svc.reserve_unpair("user")
    svc.db.reserve_peer_set(name="Gamma", host="203.0.113.7", pair_if="awgpair", pair_port=47101, peer_port=47101,
                            pair_cidr="10.99.98.0/30", listener=True, bot_username="", peer_admin_id=424242)
    assert svc.reserve_paired() and svc.reserve_peer_admin_id() == 424242


@pytest.mark.parametrize("where", ["start", "tick"])
def test_a_server_already_locked_without_a_pair_is_healed(mv, monkeypatch, caplog, where):
    """Запертый прежде: пары нет, а журнал огорожен (снятие пары до этой правки)."""
    q = _fenced(mv, monkeypatch)
    svc = q.s
    with monkeypatch.context() as m:
        m.setattr(svc, "reserve_quorum_unfence_unpaired", lambda: None, raising=False)   # снятие пары, как до правки
        svc.reserve_unpair("user")
    for k in [k for k in list(svc.__dict__) if k.startswith(("_quo_", "_rsv_q"))]:
        svc.__dict__.pop(k, None)
    assert svc.db.jrn_meta()["role"] == "follower" and _write_err(svc), "подготовка: сервер не заперт"
    caplog.set_level("WARNING", logger="awgbot.services")
    if where == "start":
        svc.reserve_quorum_leader_start()
    else:
        svc.quorum_tick()
    assert _write_err(svc) is None, f"{where}: пары нет, а запись отвергнута: {svc.db.jrn_meta()}"
    assert any("кворум" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records), \
        "снятие ограждения без строки журнала службы"


def test_unpairing_drops_the_quorum_memory_of_the_pair(mv, monkeypatch):
    q = _fenced(mv, monkeypatch)
    svc = q.s
    for k in ("_quo_fenced_since", "_rsv_qback", "_quo_noprobe_since", "_quo_hosted_in", "_quo_peer_state", "_quo_ctie"):
        svc.__dict__[k] = {"DUMMY": 1}
    svc.reserve_unpair("user")
    left = sorted(k for k in QUORUM_PAIR_MEM if k in svc.__dict__ and k != "_quo_fenced")
    assert not left, f"после снятия пары в памяти кворума осталось: {left}"
    assert not svc.__dict__.get("_quo_fenced"), "отметка ограждения пережила пару"


def test_the_named_memory_is_in_the_unpair_list():
    named = {"_quo_fenced", "_quo_fenced_since", "_rsv_qback", "_quo_noprobe_since", "_quo_hosted_in",
             "_quo_peer_state", "_quo_ctie"}
    assert named <= set(QUORUM_PAIR_MEM), sorted(named - set(QUORUM_PAIR_MEM))


# ── `gone` посреди переезда ─────────────────────────────────────────────────

@pytest.mark.parametrize("side, state", [("in", "taking"), ("in", "serving"), ("in", "releasing"),
                                         ("out", "leaving"), ("out", "away"), ("out", "returning")])
def test_gone_mid_move_keeps_the_pair(mv, caplog, side, state):
    svc = mv.svc
    if side == "in":
        svc.reserve_set_in(state)
    else:
        svc.reserve_set_out(state)
    eventkit.take(svc)
    caplog.set_level("WARNING", logger="awgbot.services")
    assert svc.reserve_peer_gone() == []
    assert svc.reserve_paired(), f"{side}={state}: пара снята словом второй стороны посреди переезда"
    assert not eventkit.taken(svc), "о снятии сказано, а пара на месте"
    assert any(r.levelname == "WARNING" and r.name == "awgbot.services" for r in caplog.records), \
        "отказ снять пару без строки журнала службы"


def test_gone_without_a_move_still_unpairs(mv):
    svc = mv.svc
    eventkit.take(svc)
    assert svc.reserve_peer_gone() == []
    assert not svc.reserve_paired()
    assert eventkit.taken(svc) == [(ev.evt_reservePair_unpaired, "", "admin", 0)]


# ── отметки «открыл бот» и имя своего бота ──────────────────────────────────

def _opened(svc) -> None:
    svc.reserve_peer_admin_opened()
    assert svc.rsv_get("rsv_peer_admin").get("opened"), "подготовка: отметка «открыл» не легла"


def test_a_new_bot_name_drops_the_opened_marks(mv, monkeypatch):
    svc = mv.svc
    monkeypatch.setattr(svc, "bot_username", "alpha_vpn_bot", raising=False)
    _opened(svc)
    assert svc.reserve_peer_admin_targets(), "подготовка: адресатов роли нет"
    monkeypatch.setattr(svc, "bot_username", "alpha_new_bot", raising=False)   # новый токен — другой бот
    assert svc.reserve_peer_admin_targets() == [], "отметки прежнего бота пережили смену его имени"
    rec = svc.rsv_get("rsv_peer_admin")
    assert not rec.get("opened") and not rec.get("opened_by"), rec
    assert svc.reserve_st_body()["admin_opened"] is False


def test_the_same_bot_name_keeps_the_opened_marks(mv, monkeypatch):
    svc = mv.svc
    monkeypatch.setattr(svc, "bot_username", "alpha_vpn_bot", raising=False)
    _opened(svc)
    monkeypatch.setattr(svc, "bot_username", "Alpha_VPN_bot", raising=False)
    assert svc.reserve_peer_admin_targets() == [rc.PEER_ADMIN]
    assert svc.reserve_st_body()["admin_opened"] is True


def test_an_unread_bot_name_changes_nothing(mv, monkeypatch):
    svc = mv.svc
    monkeypatch.setattr(svc, "bot_username", "alpha_vpn_bot", raising=False)
    _opened(svc)
    monkeypatch.setattr(svc, "bot_username", "", raising=False)       # getMe на старте не прошёл
    assert svc.reserve_peer_admin_targets() == [rc.PEER_ADMIN]
    assert svc.rsv_get("rsv_peer_admin").get("bot") == "alpha_vpn_bot"


def test_a_record_without_a_bot_name_keeps_its_marks_and_learns_the_name(mv, monkeypatch):
    svc = mv.svc
    monkeypatch.setattr(svc, "bot_username", "", raising=False)
    _opened(svc)
    assert "bot" not in svc.rsv_get("rsv_peer_admin"), "подготовка: имя записано без имени бота"
    monkeypatch.setattr(svc, "bot_username", "alpha_vpn_bot", raising=False)
    assert svc.reserve_peer_admin_targets() == [rc.PEER_ADMIN], "запись прежнего вида потеряла отметки"
    assert svc.rsv_get("rsv_peer_admin").get("bot") == "alpha_vpn_bot"


# ── повтор приглашения после перезапуска принявшего ─────────────────────────

def test_the_same_invitation_after_a_restart_of_the_acceptor_is_accepted_again(services, rsv):
    inv = Inviter()
    services.reserve_accept_go(inv.token, False)
    with pytest.raises(ServiceError):
        services.reserve_accept_parse(inv.token)          # сопряжение живо в памяти — как прежде
    invite_agent._live_set(None)                          # перезапуск процесса: эфемерная пара пропала
    info = services.reserve_accept_parse(inv.token)
    assert info["tok"].pair_id == inv.pair_id
    st = services.reserve_accept_go(inv.token, False)
    assert (st["id"], st["role"]) == (inv.pair_id, "acceptor")
    assert rsv.modes[-2:] == ["--rollback", "--join"], f"прежнее принятие не снято перед новым: {rsv.modes}"
    assert services.reserve_accept_hello_body().get("pair") == inv.pair_id, "нового сопряжения в памяти нет"


def test_its_own_invitation_is_still_refused(services, rsv):
    res = services.reserve_invite_issue()
    invite_agent._live_set(None)
    with pytest.raises(ServiceError):
        services.reserve_accept_parse(res["token"])


# ── пул Telegram ────────────────────────────────────────────────────────────

def test_the_first_failure_of_the_pool_update_goes_with_the_pair(mv):
    svc = mv.svc
    path = tgpool_mod.pool_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"first_fail_at": "2026-01-02T03:04:00+03:00", "pool": ["198.51.100.0/24"],
                                "learned": [{"prefix": "198.51.100.0/24"}]}))
    svc.reserve_unpair("user")
    data = json.loads(path.read_text())
    assert "first_fail_at" not in data, "застой анонсов прошлой пары пережил её снятие"
    assert data.get("pool") == ["198.51.100.0/24"], "пул Telegram (не о паре) снят вместе с парой"
    assert config.DATA_DIR in path.parents
