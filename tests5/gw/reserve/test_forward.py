"""Пересылка с линка к резерву: решает такт — по слову (резерва `serving`, основы `away`) вместе с фактом записи
DNS; «не знаю» факта её не меняет. События о переезде: по своему взгляду в момент открытия, раз на номер; срыв
приёма — кодом из слова резерва.

Цена ошибки: пересылка, открытая по одному слову без записи, уводит пользователей живого сервера на резерв;
закрытая по «не узнать» — рвёт им связь посреди переезда; уведомление на каждом такте — администратор глохнет к
нужному; громкое «сервер не виден» при видимом сервере — ложная тревога письмом.
"""
from __future__ import annotations

import pytest

from awgbot.agent.channels.telegram.model import Networks
from awgbot.agent.wire.pair.guest import GwState
from awgbot.core.link.model import RsvState
from awgbot.agent.wire.quorum.words import QNeed, QShare

from . import _make as M
from ._vote import see, unseen

OPEN = "evt_gateway_users_moved_to_reserve"
FAIL = "evt_gateway_reserve_move_failed"
AT = "2026-01-15T12:00:00+03:00"


def _session(rig, state: str = "serving", move: int = 7, record: tuple[str, ...] | None = None, **kw):
    """Сессия гостевого канала и первое слово резерва. `record` — что запись у авторитетного сервера называет к
    приходу слова: факт записи кэшируется (`RECORD_CACHE_S`), и решение по слову берёт его сразу."""
    if record is not None:
        rig.auth.answer = record
    rig.put(**kw)
    rsv = rig.guest()
    rsv.say(GwState(state=state, move=move, reason="dead" if state == "serving" else None, e=M.E))  # type: ignore[arg-type]
    rsv.sync()
    return rsv


def _opens(rig) -> list[str]:
    return [a["step"] for a in rig.host.calls_of("link.gw_rsv_put")]


def test_forwarding_is_closed_by_default(rig):
    rig.put()
    rig.tick()
    assert rig.api.link().open is False and "open" not in _opens(rig)


def test_serving_without_the_record_fact_keeps_forwarding_closed(rig):
    _session(rig)
    rig.auth.answer = (M.PRIMARY_IP,)
    rig.tick()
    assert rig.api.link().open is False and "open" not in _opens(rig)


def test_serving_with_the_record_fact_opens_forwarding_for_the_zone_side(rig):
    _session(rig, record=(M.RSV_IP,))
    rig.tick()
    link = rig.api.link()
    assert link.open is True and link.open_since is not None
    opened = [a for a in rig.host.calls_of("link.gw_rsv_put") if a["step"] == "open"]
    assert len(opened) == 1
    assert set(M.ZONE_NETS) & set(opened[0]["sources"]), "пересылка — для сетей стороны зоны из конфига линка"
    assert M.RECORD in rig.auth.asked, "факт записи спрошен по имени записи раздела"


def test_the_primarys_away_opens_without_the_reserve(rig):
    rig.put(M.section(state="away", move=5))
    rig.tick()
    assert rig.api.link().open is True


def test_idle_from_the_reserve_closes(rig):
    rsv = _session(rig, record=(M.RSV_IP,))
    rig.tick()
    rsv.say(GwState(state="idle", move=7, e=M.E))
    rsv.sync()
    rig.tick(5)
    assert rig.api.link().open is False and _opens(rig)[-1] == "close"


@pytest.mark.parametrize("was_open", [False, True])
def test_an_unreadable_record_fact_changes_nothing(rig, was_open):
    """Не узнать ≠ нет: отказ чтения записи не открывает и не закрывает."""
    _session(rig, record=(M.RSV_IP,) if was_open else None)
    rig.tick()
    calls = len(rig.host.calls_of("link.gw_rsv_put"))
    rig.auth.answer = None
    for _ in range(3):
        rig.tick(70)
    assert rig.api.link().open is was_open
    assert len(rig.host.calls_of("link.gw_rsv_put")) == calls, "по «не узнать» пересылка тронута"


def test_opening_while_the_own_server_is_seen_is_the_quiet_variant(rig):
    rig.qput()
    rig.probes()
    see(rig)
    _session(rig, record=(M.RSV_IP,))
    rig.tick()
    told = rig.events.of(OPEN)
    assert [e.variant for e in told] == ["seen"]
    assert told[0].fields["move"] == 7 and told[0].fields["record"] == M.RECORD


def test_opening_while_the_own_server_is_not_seen_is_the_critical_variant(rig):
    rig.qput()
    rig.probes()
    unseen(rig)
    _session(rig, record=(M.RSV_IP,))
    rig.tick()
    assert [e.variant for e in rig.events.of(OPEN)] == ["dead"], "сервер не виден — критичный вариант (письмо)"


@pytest.mark.parametrize("quorum", [False, True])
def test_opening_without_a_clear_see_is_the_critical_variant(rig, quorum):
    """Ни «вижу», ни «не вижу» (взгляд ещё `new` или раздела `quorum` нет) — сервер не виден ясно: громкий вариант."""
    if quorum:
        rig.qput()
        rig.qtick()
        assert rig.api.vote().view == "new", "подготовка: взгляд ещё не сложился"
    _session(rig, record=(M.RSV_IP,))
    rig.tick()
    assert [e.variant for e in rig.events.of(OPEN)] == ["dead"]


def test_the_move_notice_names_the_second_server(rig):
    """В уведомлении о переезде — имя резерва (второго сервера), а не своего сервера."""
    _session(rig, record=(M.RSV_IP,))
    rig.tick()
    told = rig.events.of(OPEN)
    assert told and told[0].fields["reserve"] == M.PEER != M.NAME
    assert told[0].fields["address"] == M.RSV_IP


def test_the_move_is_told_once_per_move_number(rig):
    """Событие — в момент открытия пересылки: повторное открытие того же номера молчит, открытие под новым номером —
    новое событие."""
    rsv = _session(rig, record=(M.RSV_IP,))
    for _ in range(4):
        rig.tick(5)
    assert len(rig.events.of(OPEN)) == 1
    rsv.say(GwState(state="idle", move=7, e=M.E))
    rsv.sync()
    rig.tick(5)
    rsv.say(GwState(state="serving", move=7, reason="dead", e=M.E))
    rsv.sync()
    rig.tick(5)
    assert len(rig.events.of(OPEN)) == 1, "то же открытие того же номера — снова сказано"
    rsv.say(GwState(state="idle", move=7, e=M.E))
    rsv.sync()
    rig.tick(5)
    rsv.say(GwState(state="serving", move=8, reason="dead", e=M.E))
    rsv.sync()
    rig.tick(5)
    assert [e.fields["move"] for e in rig.events.of(OPEN)] == [7, 8], "новый номер переезда — новое уведомление"


def test_the_move_notice_is_not_repeated_after_a_restart(rig):
    _session(rig, record=(M.RSV_IP,))
    rig.tick()
    assert len(rig.events.of(OPEN)) == 1
    rig.restart()
    rsv = rig.guest()
    rsv.say(GwState(state="serving", move=7, reason="dead", e=M.E))
    rsv.sync()
    rig.tick(5)
    assert rig.events.of(OPEN) == [], "после перезапуска о том же переезде сказано снова"
    assert rig.api.link().open is True


def _gave_point(rig):
    """Шлюз не видит свой сервер и отдал кандидату (резерву) точку ключа кворума."""
    rsv = _session(rig, state="idle", move=0)
    rig.qput()
    rig.probes()
    unseen(rig)
    rsv.sync()
    rsv.say(QNeed(l="a", q_gen=2, since=AT, qf=M.QF))
    assert [w for w in rsv.sync() if isinstance(w, QShare)], "подготовка: точка отдана"
    return rsv


def test_a_failed_move_is_told_with_the_code_of_the_reserve(rig):
    """Срыв приёма после точки, отданной этим шлюзом: одно событие с кодом `why` и именем второго сервера."""
    rsv = _gave_point(rig)
    rsv.say(GwState(state="idle", move=4, e=M.E, why="blocked"))
    rsv.sync()
    rig.tick(5)
    fails = rig.events.of(FAIL)
    assert len(fails) == 1 and fails[0].fields["reason"] == "blocked"
    assert fails[0].fields["reserve"] == M.PEER != M.NAME, "в событии о срыве — имя резерва, а не своего сервера"
    assert rig.events.of(OPEN) == []


def test_a_failed_move_is_told_once_per_given_point(rig):
    rsv = _gave_point(rig)
    for _ in range(2):
        rsv.say(GwState(state="idle", move=4, e=M.E, why="blocked"))
        rsv.sync()
        rig.tick(5)
    assert len(rig.events.of(FAIL)) == 1, "срыв той же попытки сказан снова"


def test_a_failure_code_without_a_given_point_tells_nothing(rig):
    """Код срыва — только шлюзу, отдавшему точку: чужая попытка — не его уведомление."""
    rsv = _session(rig, state="idle", move=0)
    rsv.say(GwState(state="idle", move=4, e=M.E, why="blocked"))
    rsv.sync()
    rig.tick(5)
    assert rig.events.of(FAIL) == []


def test_a_state_without_a_failure_code_tells_no_failure(rig):
    _session(rig, state="idle", move=3)
    rig.tick(5)
    assert rig.events.of(FAIL) == []


def test_serving_asks_for_a_reresolve_of_the_uplink_to_the_second_server(rig):
    """Переезд: аплинк — на адрес второго сервера по записи сразу (`expect` — адрес резерва из раздела)."""
    _session(rig, record=(M.RSV_IP,))
    rig.tick()
    follows = rig.gw.calls_of("uplink_follow")
    assert follows and (follows[0]["name"], follows[0]["expect"]) == (M.RECORD, M.RSV_IP)


# ── «не узнать» состояние пересылки ──────────────────────────────────────────
def test_an_unanswered_host_decides_nothing_about_forwarding(rig):
    """Служба хоста не ответила, открыта ли пересылка, — это не «закрыта»: три такта подряд ни перезаписи «открыта
    с», ни вызова скрипта, ни коммита (снимок серверу не будится)."""
    rig.put(M.section(state="away", move=5))
    rig.tick()
    link = rig.api.link()
    assert link.open is True, "подготовка: пересылка открыта"
    since, puts = link.open_since, len(_opens(rig))
    commits: list[object] = []
    rig.st.kernel.on_commit(lambda c: commits.append(c.owners) if "gw.reserve" in c.owners else None)
    rig.host.reset("link.gw_rsv_state").refuse("link.gw_rsv_state", "unavailable", why="connect", detail="DUMMY")
    for _ in range(3):
        rig.tick(5)
    assert len(_opens(rig)) == puts, "пересылка «открыта» заново, пока служба хоста молчала"
    assert commits == [], "такт писал, пока служба хоста молчала (снимок серверу — каждые 5 с)"
    rig.host.reset("link.gw_rsv_state").answer_with("link.gw_rsv_state", lambda: RsvState(
        conf=rig.scene.conf, up=rig.scene.up, open=rig.scene.open, sources=rig.scene.sources, tg=rig.scene.tg))
    rig.tick(5)
    assert rig.api.link().open_since == since, "«открыта с» переписано после молчания службы хоста"


def test_the_spare_source_of_forwarding_is_read_outside_the_transaction(rig):
    """AllowedIPs стороны зоны источников не дали — подсеть пользователей из юнита обвязки; служба хоста за ней ходит
    до транзакции записи, а не внутри неё."""
    rig.telegram.reset("networks").answer("networks", Networks(core=(), learned=(), out=M.TG_OUT + M.ZONE_NETS))
    inside: list[bool] = []

    def env() -> object:
        ran_now: list[int] = []
        rig.st.kernel.after_commit(lambda: ran_now.append(1))   # вне транзакции исполняется сразу
        inside.append(not ran_now)
        return M.env_fact()

    rig.gw.reset("env").answer_with("env", env)
    rig.put(M.section(state="away", move=5))
    rig.tick()
    opened = [a for a in rig.host.calls_of("link.gw_rsv_put") if a["step"] == "open"]
    assert opened and [str(n) for n in opened[0]["sources"]] == ["10.8.0.0/24"], opened
    assert inside and not any(inside), "служба хоста позвана внутри транзакции записи"


def test_a_point_released_by_the_candidate_before_the_move_is_not_a_failed_move(rig):
    """`qrel` до начала попытки: «не забираю» — отметка отданной точки снята, и срыв чужой попытки позже этому
    шлюзу не приписывается."""
    from awgbot.agent.wire.quorum.words import QRel
    rsv = _gave_point(rig)
    rsv.say(QRel(l="a", e=M.E))
    rsv.say(GwState(state="idle", move=4, e=M.E, why="blocked"))
    rsv.sync()
    rig.tick(5)
    assert rig.events.of(FAIL) == []
