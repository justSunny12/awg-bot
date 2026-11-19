"""Такт `reserve.endpoint`: «запомнить адрес» (свежее рукопожатие, адрес ядра не тот, что в конфиге, тот же адрес два
такта подряд с ростом приёма — в конфиг линка; имя администратора не трогается; смена адреса — событие раз на адрес)
и `you` — где ядро видит вторую сторону (поле `st.you`)."""
from __future__ import annotations

from dataclasses import replace

from awgbot.agent.kernel.host.errors import HostRefused
from awgbot.agent.reserve.session.model import SEEN_FRESH_S, SEEN_TWICE_S

from ._make import KERNEL_EP, LINK, PEER, refusal


def _puts(rig) -> list:
    return [c["endpoint"] for c in rig.pair_host.calls_of("endpoint_put")]


def _changed(rig) -> list:
    return rig.events.of("evt_reservePair_peer_address_changed")


def _tick(rig, seconds: float = 15, grow: bool = True) -> None:
    if grow and rig.rx is not None:
        rig.rx += 500
    rig.endpoint_tick(seconds)


def test_the_same_fresh_address_twice_with_rx_growing_is_written_once_and_said_once(inviter):
    """Цена ошибки: второй сервер сменил публичный адрес — линк пары держится только до перезапуска (в конфиге
    прежний), а администратор не знает, что адрес сменился."""
    _tick(inviter)
    _tick(inviter)
    assert _puts(inviter) == [KERNEL_EP], "адрес из ядра не лёг в конфиг линка ровно один раз"
    assert inviter.pair_host.calls_of("endpoint_put")[0]["link"].iface == LINK
    changed = _changed(inviter)
    assert len(changed) == 1 and changed[0].fields == {"peer": PEER, "addr": KERNEL_EP.split(":")[0]}
    inviter.conf_ep = KERNEL_EP                           # конфиг догнал
    _tick(inviter)
    _tick(inviter)
    assert _puts(inviter) == [KERNEL_EP] and len(_changed(inviter)) == 1, "запись или событие повторились"


def test_one_sighting_is_not_enough(inviter):
    """Цена ошибки: случайный пакет с чужого адреса переписывает конфиг линка пары."""
    _tick(inviter)
    assert _puts(inviter) == []


def test_no_growth_of_rx_writes_nothing(inviter):
    """Цена ошибки: адрес, через который ничего не приходит, ложится в конфиг — линк уходит в пустоту."""
    _tick(inviter, grow=False)
    _tick(inviter, grow=False)
    assert _puts(inviter) == []


def test_a_stale_handshake_writes_nothing(inviter):
    """Цена ошибки: адрес давно умершего рукопожатия переписывает верный адрес в конфиге."""
    inviter.handshake_age = SEEN_FRESH_S + 20
    _tick(inviter)
    _tick(inviter)
    assert _puts(inviter) == [] and _changed(inviter) == []


def test_a_name_in_the_config_is_left_as_it_is(inviter):
    """Цена ошибки: имя, вписанное администратором (оно и переживает смену адреса), заменяется адресом."""
    inviter.conf_ep = "beta.example.org:51831"
    _tick(inviter)
    _tick(inviter)
    assert _puts(inviter) == []


def test_a_new_port_of_the_same_address_is_written_without_a_word(inviter):
    """Цена ошибки: «адрес второго сервера сменился» на смене одного порта NAT."""
    inviter.kernel_ep = "203.0.113.7:52000"
    _tick(inviter)
    _tick(inviter)
    assert _puts(inviter) == ["203.0.113.7:52000"]
    assert _changed(inviter) == []


def test_a_restart_between_two_ticks_keeps_the_count_while_the_record_is_fresh(inviter):
    """Цена ошибки: перезапуски агента (обновление, сбой) между тактами не дают адресу лечь в конфиг никогда."""
    _tick(inviter)
    inviter.rebuild()
    _tick(inviter)
    assert _puts(inviter) == [KERNEL_EP], "счёт «двух тактов» не пережил перезапуск"


def test_an_old_sighting_starts_the_count_again(inviter):
    """Цена ошибки: наблюдение недельной давности и одно свежее считаются «два такта подряд»."""
    _tick(inviter)
    _tick(inviter, seconds=SEEN_TWICE_S + 30)
    assert _puts(inviter) == [], "старое наблюдение засчитано вторым тактом"
    _tick(inviter)
    assert _puts(inviter) == [KERNEL_EP]


def test_a_refused_write_is_retried_and_said_only_when_written(inviter):
    """Цена ошибки: отказ службы хоста один раз — и адрес не пишется больше никогда; или событие о смене без записи."""
    inviter.pair_host.reset("endpoint_put").raises("endpoint_put", refusal("link.pair_endpoint_put"))
    _tick(inviter)
    _tick(inviter)
    assert _changed(inviter) == [], "событие о смене адреса без записи"
    inviter.pair_host.reset("endpoint_put").answer("endpoint_put", None)
    _tick(inviter)
    assert _puts(inviter)[-1] == KERNEL_EP and len(_changed(inviter)) == 1


def test_an_unread_link_writes_nothing(inviter):
    """Цена ошибки: непрочитанный линк («не узнать») читается как «адрес пропал» и затирает конфиг."""
    inviter.rx = None
    for _ in range(3):
        try:
            _tick(inviter)
        except HostRefused:
            pass                                          # такт вправе отпустить отказ — запись важнее
    assert _puts(inviter) == []


# ── you ──────────────────────────────────────────────────────────────────────
def test_you_is_the_kernel_address_without_port_when_the_handshake_is_fresh(inviter):
    """Цена ошибки: шлюзы основы и вторая сторона получают устаревший адрес — проба идёт не туда."""
    _tick(inviter)
    assert inviter.session.you() == KERNEL_EP.split(":")[0]


def test_you_is_none_without_a_fresh_handshake(inviter):
    """Цена ошибки: адрес давно молчащей стороны подсказывается шлюзам как свежий."""
    inviter.handshake_age = SEEN_FRESH_S + 20
    _tick(inviter)
    assert inviter.session.you() is None
    inviter.handshake_age = None
    _tick(inviter)
    assert inviter.session.you() is None


def test_my_st_says_where_i_see_the_other_side(inviter):
    """Цена ошибки: вторая сторона не узнаёт, что её видят с другого адреса, — сверка «собственный адрес отличается»
    у неё молчит."""
    _tick(inviter)
    inviter.run()
    _, _, mine = inviter.open()
    assert mine.word.you == KERNEL_EP.split(":")[0]


def test_a_changed_you_makes_the_st_go_again(inviter):
    """Цена ошибки: смена адреса второй стороны не доходит до неё до первой смены других частей `st`."""
    _tick(inviter)
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.kernel_ep = "203.0.113.9:51831"
    _tick(inviter)
    inviter.live_tick(5, grow=True)
    sts = [g for g in inviter.drain(peer, side) if g.kind == "st"]
    assert len(sts) == 1 and sts[0].word.you == "203.0.113.9"


def test_nothing_is_written_or_told_while_an_invitation_is_running(inviter):
    """Цена ошибки: адрес, с которого стучится линк приглашения, ложится в конфиг пары и подсказывается шлюзам."""
    inviter.pair_view = replace(inviter.pair_view, state="waiting")
    _tick(inviter)
    _tick(inviter)
    assert _puts(inviter) == [] and _changed(inviter) == []
    assert inviter.session.you() is None


def test_nothing_is_written_before_the_first_session_on_the_new_keys(inviter):
    """Цена ошибки: пара, ещё не подтверждённая первой сессией, переписывает конфиг линка адресом, который могла
    показать чужая сторона, — и снятие неподтверждённой пары это уже не откатит."""
    inviter.pair_view = replace(inviter.pair_view, confirmed=False)
    _tick(inviter)
    _tick(inviter)
    assert _puts(inviter) == [] and inviter.session.you() is None
    inviter.pair_view = replace(inviter.pair_view, confirmed=True)
    _tick(inviter)
    _tick(inviter)
    assert _puts(inviter) == [KERNEL_EP], "после подтверждения пары адрес так и не пишется"
