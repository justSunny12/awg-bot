"""Исход переключения решает живой конфиг линка, а не ответ постановки; временный отказ при чтении стоящего конфига
на `link_go`; постановка, не завершившаяся в срок (в том числе после перезапуска агента).

Цена ошибки: отказ постановки, которую служба хоста довела после срока вызова, принят за «скрипт отказал» — конфиги
перехода стёрты, серверу отказ, а шлюз уже на новых ключах: линк мёртв, возвращаться не на что; повтор после
неизвестного исхода ставит новый конфиг вслепую второй раз; перезапуск службы хоста в момент `link_go` — метка отказа
на сутки и «новые ключи не поднялись» человеку, хотя ничего не трогали; агент, упавший посреди постановки и
поднявшийся через полчаса, ставит новые ключи заново, хотя сервер давно вернулся на прежние.
"""
from __future__ import annotations

from awgbot.agent.gw.host.model import Applied
from awgbot.agent.gw.rekey import model as rekey_model
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.wire.gwchan.doc import LinkConf
from awgbot.proto.errors import ApiError, HostRefusal

from ._make import FAILED, K_NEW, K_OLD, RID, STANDING, Crash, invited, keys_of, restart, server_word, ticks

FAILED_APPLIED = Applied(state="failed", changed=(), how=None, why="link_refused", detail="DUMMY refused")
UNKNOWN = Applied(state="retry", changed=(), how=None, why="unknown", detail="DUMMY timeout")
TEMPORARY = ApiError("unavailable", {"via": "core", "op": "link.gw_link_get", "code": "unavailable", "why": "connect"})


def _go(w) -> None:
    w.p.word("link_go", server_word("link_go", {"id": RID}))


def _events(w) -> list[str]:
    return [e.kind for e in w.st.events.emitted]


def _declined(w) -> list[tuple[str, str, str]]:
    return [a for a in w.scene.acks() if a[1] == "declined"]


def _apply_then(w, outcome: Applied) -> None:
    """Следующая постановка доходит до хоста (конфиг встаёт), а ответ — `outcome` (служба хоста довела скрипт после
    срока вызова)."""
    def landed(text: str) -> None:
        w.scene.live = text
    w.scene.on_switch = landed
    w.scene.outcomes = [outcome]


def _live_conf(w, *, raises: BaseException | None = None) -> None:
    g = w.scene.gwhost.reset("link_conf")
    if raises is not None:
        g.raises("link_conf", raises)
    else:
        g.answer_with("link_conf", lambda: None if w.scene.live is None else LinkConf(conf=w.scene.live))


# ── отказ постановки, а стоит новый ─────────────────────────────────────────

def test_a_failed_answer_with_the_new_conf_standing_is_a_switch(w):
    invited(w.p)
    _apply_then(w, FAILED_APPLIED)
    _go(w)
    w.scene.on_switch = None
    assert w.p.api.state().phase == "switched", "отказ постановки при стоящем новом конфиге сорвал переход"
    assert _declined(w) == [] and FAILED not in _events(w)
    assert len(w.scene.channel.calls_of("reconnect")) == 1, "сессия на прежних ключах не закрыта"
    # запись для возврата цела: без ответа сервера такт возвращает прежний
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    assert w.scene.switched_keys()[-1].priv == K_OLD and keys_of(w.scene.live).priv == K_OLD


def test_a_failed_answer_with_the_live_conf_unread_keeps_the_transition_for_the_tick(w):
    invited(w.p)
    w.scene.outcomes = ["failed"]

    def unread_after_the_put(text: str) -> None:
        _live_conf(w, raises=TEMPORARY)
    w.scene.on_switch = unread_after_the_put
    _go(w)
    w.scene.on_switch = None
    assert w.p.api.state().phase == "switched" and _declined(w) == [] and _events(w) == []
    _live_conf(w)                                # живой конфиг снова читается: стоит прежний — ставим заново
    w.st.clock.shift(seconds=rekey_model.TICK_S)
    w.p.tick()
    assert len(w.scene.switches) == 2 and keys_of(w.scene.live).priv == K_NEW


def test_a_failed_answer_with_the_old_conf_standing_declines(w):
    invited(w.p)
    w.scene.outcomes = ["failed"]
    _go(w)
    assert w.scene.live == STANDING
    assert [a[:2] for a in _declined(w)] == [(RID, "declined")] and _events(w) == [FAILED]
    assert w.p.api.state().phase == "declined"


# ── неизвестный исход: повтор сначала сверяет живой конфиг ──────────────────

def test_after_an_unknown_outcome_the_tick_does_not_put_the_new_conf_twice(w):
    invited(w.p)
    _apply_then(w, UNKNOWN)
    _go(w)
    w.scene.on_switch = None
    assert w.p.api.state().phase == "switched" and len(w.scene.switches) == 1
    reconnects = len(w.scene.channel.calls_of("reconnect"))
    w.st.clock.shift(seconds=rekey_model.TICK_S)
    w.p.tick()
    assert len(w.scene.switches) == 1, "после неизвестного исхода новый конфиг поставлен вслепую второй раз"
    assert len(w.scene.channel.calls_of("reconnect")) == reconnects + 1, "переключение не доведено"
    w.st.clock.shift(seconds=rekey_model.SWITCH_S - 20)
    w.p.tick()
    assert len(w.scene.switches) == 1, "отсчёт ответа сервера не от признания переключения"
    assert _declined(w) == [] and _events(w) == []


def test_after_an_unknown_outcome_with_the_old_conf_standing_the_tick_puts_again(w):
    invited(w.p)
    w.scene.outcomes = [UNKNOWN]
    _go(w)
    w.st.clock.shift(seconds=rekey_model.TICK_S)
    w.p.tick()
    assert len(w.scene.switches) == 2 and keys_of(w.scene.live).priv == K_NEW


# ── временный отказ при чтении стоящего конфига на `link_go` ────────────────

def test_a_temporary_refusal_reading_the_standing_conf_on_link_go_keeps_ready(w):
    invited(w.p)
    _live_conf(w, raises=TEMPORARY)
    _go(w)
    assert w.p.api.state().phase == "ready", "временный отказ службы хоста сорвал переход"
    assert _declined(w) == [] and _events(w) == [] and w.scene.switches == []
    _live_conf(w)
    _go(w)                                       # сервер повторил `link_go`
    assert w.p.api.state().phase == "switched" and keys_of(w.scene.live).priv == K_NEW


def test_a_temporary_refusal_of_the_host_side_form_keeps_ready_too(w):
    invited(w.p)
    _live_conf(w, raises=HostRefused(HostRefusal(op="link.gw_link_get", code="unavailable", why="absent")))
    _go(w)
    assert w.p.api.state().phase == "ready" and _declined(w) == [] and _events(w) == []


def test_a_refusal_in_substance_reading_the_standing_conf_still_declines(w):
    invited(w.p)
    _live_conf(w, raises=HostRefused(HostRefusal(op="link.gw_link_get", code="failed", why="read")))
    _go(w)
    assert [a[1:] for a in _declined(w)] == [("declined", "host")] and _events(w) == [FAILED]


# ── постановка не завершилась в срок ────────────────────────────────────────

def test_after_a_long_restart_mid_switch_the_new_conf_is_not_put_again(w):
    """Агент упал посреди постановки, служба хоста её довела; поднялся через полчаса — возврат на прежний и поиск."""
    invited(w.p)

    def landed(text: str) -> None:
        w.scene.live = text
    w.scene.on_switch = landed
    w.scene.outcomes = [Crash()]
    try:
        _go(w)
    except Crash:
        pass
    w.scene.on_switch = None
    w.st.clock.shift(seconds=1800)
    p2 = restart(w.st, w.scene)
    p2.start()
    keys = [k.priv for k in w.scene.switched_keys()]
    assert keys == [K_NEW, K_OLD], f"после долгого перезапуска новые ключи поставлены заново: {keys}"
    assert p2.api.state().phase == "back" and _events(w) == [FAILED]


def test_after_a_long_restart_with_the_old_conf_standing_the_switch_is_declined(w):
    invited(w.p)
    w.scene.outcomes = [Crash()]
    try:
        _go(w)
    except Crash:
        pass
    w.st.clock.shift(seconds=1800)
    p2 = restart(w.st, w.scene)
    p2.start()
    assert len(w.scene.switches) == 1, "после долгого перезапуска конфиг перехода поставлен заново"
    assert [a[1:] for a in _declined(w)] == [("declined", "busy")] and p2.api.state().phase == "declined"


def test_a_late_switch_with_the_live_conf_unread_goes_back_and_searches(w):
    """Срок вышел, а стоящий конфиг не прочитан: новые ключи могли встать. Отказ серверу стёр бы оба конфига перехода и
    оставил шлюз на ключах, которых сервер уже не ждёт, — ставится прежний, и начинается поиск."""
    invited(w.p)
    _apply_then(w, UNKNOWN)
    _go(w)
    w.scene.on_switch = None
    _live_conf(w, raises=TEMPORARY)
    w.st.clock.shift(seconds=rekey_model.SWITCH_S + 5)
    w.p.tick()
    assert _declined(w) == [], "«не узнать» принято за «новые ключи не встали»"
    assert [k.priv for k in w.scene.switched_keys()] == [K_NEW, K_OLD], "прежний конфиг не поставлен"
    assert w.p.api.state().phase == "back" and keys_of(w.scene.live).priv == K_OLD
    # оба конфига целы: линк на прежних молчит — поиск пробует новые
    _live_conf(w)
    w.scene.alive = False
    ticks(w.st, w.p, w.scene, 2 * rekey_model.SEARCH_STEP_S[0])
    assert K_NEW in [k.priv for k in w.scene.switched_keys()][2:], "после возврата второй конфиг не пробуется"


def test_after_a_short_restart_mid_switch_the_landed_conf_is_taken_as_the_switch(w):
    invited(w.p)

    def landed(text: str) -> None:
        w.scene.live = text
    w.scene.on_switch = landed
    w.scene.outcomes = [Crash()]
    try:
        _go(w)
    except Crash:
        pass
    w.scene.on_switch = None
    p2 = restart(w.st, w.scene)
    p2.start()
    assert len(w.scene.switches) == 1, "новый конфиг уже стоял, а его поставили второй раз"
    assert p2.api.state().phase == "switched" and len(w.scene.channel.calls_of("reconnect")) == 1


def test_a_switch_busy_for_the_whole_term_still_declines_with_busy(w):
    invited(w.p)
    w.scene.outcomes = ["busy"] * 20
    _go(w)
    for _ in range(rekey_model.SWITCH_S // rekey_model.TICK_S + 2):
        w.st.clock.shift(seconds=rekey_model.TICK_S)
        w.p.tick()
    assert [a[1:] for a in _declined(w)] == [("declined", "busy")]
    assert keys_of(w.scene.live).priv == K_OLD
