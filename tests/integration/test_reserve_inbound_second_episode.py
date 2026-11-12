"""Второй приём пользователей на том же резерве не наследует поля прошлого эпизода
(agent/reserve/move/inbound_keep.py `EPISODE_RESET`; начала приёма — move/inbound_go.py,
opening/opening.py; срыв — move/inbound.py `_take_fail`).

Состояние приёма — одна запись на все эпизоды, и переход состояния сливает поля с прежними. Поле
хода, оставшееся от прошлого приёма, новый читал как своё: режим serve зоны новому гостю не
ставился, срок ожидания гостя считался от «done» прошлого эпизода, возврат не ждал реплики.

Цена ошибки: после первого же переезда и возврата резерв больше не может принять пользователей
аварийно — открытие по точкам или коду срывается через секунды после «done» («гость не
поднялся»); после перезагрузки резерва — тем более (отметка «done» из прошлой загрузки).
"""
from __future__ import annotations

import pytest

from awgbot.common import backoff
from awgbot.domain.services.reserve import inbound, inbound_keep
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_move import sent
from tests.integration.test_reserve_hosting import _taking, host
from tests.integration.test_reserve_record_unknown import CODE, POINTS

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv
__all__ = ["host"]

# что оставил бы прошлый эпизод: значение, которое новый приём принял бы за своё
STALE = {"served": True, "done_mono": 12345.0, "clone_at": "DUMMY", "up_resent": 12345.0, "taken_at": "DUMMY",
         "k_passed_at": "DUMMY", "tg_retry_mono": 12345.0, "jgap": 3, "jlost": 2, "released_at": "DUMMY",
         "replica_at": "DUMMY", "resume_mono": 12345.0, "back_pending": True, "jrn_back": {"e": 1},
         "rec_moved": True, "rec_fact": True, "keep_k": "serve", "serve_due": True, "rec_done": True}


@pytest.fixture(autouse=True)
def _steady(monkeypatch):
    monkeypatch.setattr(backoff.random, "uniform", lambda a, b: 1.0)


def _stale(host) -> None:
    assert set(STALE) <= set(inbound_keep.EPISODE_RESET), "подготовка называет поле вне перечня эпизода"
    host.svc.rsv_update("rsv_in", **STALE)


def _emergency(host, monkeypatch, by: str) -> None:
    svc = host.svc
    monkeypatch.setattr(svc, "reserve_auto_block", lambda: "")
    monkeypatch.setattr(svc, "_code_block", lambda: "")
    monkeypatch.setattr(svc, "reserve_zone_shell_ensure", lambda: None)
    secret, kind = (dict(POINTS), "dead") if by == "points" else (dict(CODE), "code")
    svc.reserve_open_by_points(secret, kind, "q")
    assert svc.reserve_in() == "taking", "подготовка: открытие не пошло"


def _start(host, monkeypatch, how: str) -> None:
    if how == "button":
        _taking(host)
    else:
        _emergency(host, monkeypatch, how)


@pytest.mark.parametrize("how", ["button", "points", "code"])
def test_no_field_of_the_previous_episode_survives_the_start_of_a_new_one(host, monkeypatch, how):
    _stale(host)
    _start(host, monkeypatch, how)
    inn = host.svc.rsv_get("rsv_in")
    left = {k: inn.get(k) for k in STALE if inn.get(k) not in (inbound_keep.EPISODE_RESET[k], None)
            and inn.get(k) == STALE[k]}
    assert left == {}, f"новый приём унаследовал поля прошлого эпизода: {left}"


@pytest.mark.parametrize("how", ["button", "points", "code"])
def test_the_second_hosting_gets_the_serve_mode_and_its_own_wait_for_the_guest(host, monkeypatch, how):
    """Прошлый эпизод оставил «serve поставлен» и отметку «done» давностью больше срока ожидания гостя."""
    svc = host.svc
    svc.rsv_update("rsv_in", served=True, done_mono=host.clock.t - 10 * inbound.TAKEN_WAIT_S)
    _start(host, monkeypatch, how)
    svc.rsv_update("rsv_in", deadline=host.clock.t + inbound.OPEN_WAIT_S)
    before = host.zone.names().count("serve")
    host.zone.status = {"step": "done"}
    acts = svc.reserve_in_tick()
    assert host.zone.names().count("serve") == before + 1, "режим serve новому гостю не поставлен"
    assert svc.reserve_in() == "taking" and "down" not in sent(acts), "приём сорван сразу после done"
    host.clock.advance(5)
    assert "down" not in sent(svc.reserve_in_tick()) and svc.reserve_in() == "taking", (
        "срок ожидания гостя считается от done прошлого эпизода")


def test_a_failed_hosting_leaves_no_episode_fields_behind(host):
    svc = host.svc
    _taking(host)
    _stale(host)
    host.zone.status = {"step": "fail", "reason": "DUMMY-reason"}
    svc.reserve_in_tick()
    inn = svc.rsv_get("rsv_in")
    assert svc.reserve_in() == "idle"
    assert {k: inn.get(k) for k in STALE if inn.get(k) == STALE[k]} == {}


def test_the_reset_list_covers_the_fields_the_hosting_writes_about_its_episode():
    """Поле хода, которое приём пишет, а начало нового приёма не называет, — в перечне сброса.
    Между эпизодами живут только пересылка хвоста, демпфер после срыва и отметки ключей."""
    import ast
    from pathlib import Path

    root = Path(inbound.__file__).resolve().parents[3] / "agent"
    written: dict[str, str] = {}
    for path in sorted(list((root / "reserve").rglob("*.py")) + list((root / "channels").rglob("*.py"))):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            first = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else None
            if name == "reserve_set_in" or (name == "rsv_update" and first == "rsv_in"):
                for kw in node.keywords:
                    if kw.arg:
                        written.setdefault(kw.arg, f"{path.name}:{node.lineno}")
    # что каждое начало приёма ставит само (opening.py, inbound_go.py) или что о приёме в целом
    named_by_start = {"kind", "gen", "why", "case", "extra", "by", "open_started", "deadline", "deadline_boot", "up_sent",
                      "tg_taken", "tg_take_forced", "tg_wait", "webhook_foreign", "webhook_stalled", "peer_tg_taken",
                      "jrn_released", "pult_back", "pult_retaken", "pult_told", "sealed", "k_passed", "oid", "eph_sent",
                      "ended_auto", "dead_since", "guest_ro", "rearm_ask", "rearm_tg", "step", "step_at", "state", "since"}
    between = {"relay_at", "relay_flush_due", "relay_last_traffic", "relay_pkts", "relay_prev", "relay_redraw", "relay_to",
               "relay_until", "fail_at", "failing", "reason", "exposed"}
    loose = {k: at for k, at in written.items()
             if k not in inbound_keep.EPISODE_RESET and k not in named_by_start and k not in between}
    assert loose == {}, f"поля эпизода приёма вне перечня сброса: {loose}"
