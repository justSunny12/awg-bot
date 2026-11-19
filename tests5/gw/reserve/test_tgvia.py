"""Обход прямого канала к Telegram через резерв: включается, когда аплинк молчит дольше `TG_STALE_S`, а линк к
резерву свежий и раздел разрешает (`tg`); выключается двумя удачными пробами аплинка подряд или с уходом раздела;
смена пути — сигналом `sig_gateway_tg_path{via}` (сессию Bot API пересоздаёт бот), уведомление — раз на эпизод.

Цена ошибки: обход, не включившийся при мёртвом аплинке, — бот шлюза немой ровно тогда, когда он нужен; обход,
не выключившийся, — Telegram навсегда через резерв; без сигнала бот держит сокеты старого пути и молчит.
"""
from __future__ import annotations

from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.gw.reserve import model as m

from . import _make as M

VIA = "evt_gateway_tg_via_reserve"


def _dead_uplink(rig, *, age: int = m.TG_STALE_S + 120, **kw) -> None:
    """Аплинк молчит — по живому рукопожатию (`uplink_peer`); факт такта (`uplink`) — для Endpoint на панели."""
    rig.gw.reset("uplink").answer("uplink", M.uplink_fact(age=age, **kw))
    rig.gw.reset("uplink_peer").answer("uplink_peer", M.uplink_peer_fact(age=age))


def _live_uplink(rig) -> None:
    rig.gw.reset("uplink").answer("uplink", M.uplink_fact(age=20))
    rig.gw.reset("uplink_peer").answer("uplink_peer", M.uplink_peer_fact(age=20))


def _run(rig, seconds: int, step: int = m.TG_CHECK_S) -> None:
    for _ in range(seconds // step):
        rig.tick(step)


def _tg_calls(rig) -> list[bool]:
    return [a["on"] for a in rig.host.calls_of("link.gw_rsv_tg")]


def _via(rig) -> list[object]:
    return [s.fields["via"] for s in rig.events.signalled if s.name == "sig_gateway_tg_path"]


def test_a_dead_uplink_with_a_live_reserve_link_switches_the_bypass_on(rig):
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    via = rig.api.tgvia()
    assert via.on is True and via.since is not None
    assert _tg_calls(rig)[-1] is True, "метка сокетов Bot API — через линк к резерву"
    assert _via(rig) == [True], "смена пути — одним сигналом боту"
    told = rig.events.of(VIA)
    assert len(told) == 1 and told[0].fields["server"] == M.NAME and told[0].fields["reserve"] == M.PEER


def test_the_bypass_notice_and_signal_go_once_per_episode(rig):
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 600)
    assert len(rig.events.of(VIA)) == 1 and _via(rig) == [True]


def test_without_the_flag_of_the_section_there_is_no_bypass(rig):
    rig.put(M.section(tg=False))
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 120)
    assert rig.api.tgvia().on is False and True not in _tg_calls(rig) and rig.events.of(VIA) == []


def test_a_live_uplink_keeps_the_direct_path(rig):
    rig.put()
    _run(rig, 300)
    assert rig.api.tgvia().on is False and _via(rig) == []


def test_a_dead_reserve_link_gives_no_bypass(rig):
    """Линк к резерву «свежий» — поднят и резерв на связи по живости: резерв, замолчавший до аплинка, обхода не даёт."""
    rig.put()
    rig.tick()
    rig.scene.alive = False
    for _ in range(20):
        rig.tick(5)
    assert rig.api.link().seen == "down", "подготовка: резерв не отвечает"
    _dead_uplink(rig)
    _run(rig, 300)
    assert rig.api.tgvia().on is False, "обход через молчащий резерв — бот немой и так"


def test_two_good_uplink_probes_in_a_row_switch_the_bypass_off(rig):
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    assert rig.api.tgvia().on is True
    rig.net.uplink_answers = [True, True]
    _run(rig, 300)
    assert rig.api.tgvia().on is True, "ответы пробы при старом рукопожатии аплинка — аплинк ещё не жив"
    _live_uplink(rig)
    rig.net.uplink_answers = [True, True]
    _run(rig, 300)
    assert rig.api.tgvia().on is False
    assert _tg_calls(rig)[-1] is False and _via(rig) == [True, False]
    assert rig.net.uplink_asked[0] == ("awgup", "10.8.0.1"), "проба — к резолверу подсети пользователей через аплинк"


def test_a_missed_probe_between_two_good_ones_keeps_the_bypass(rig):
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    _live_uplink(rig)
    rig.net.uplink_answers = [True, False, True]
    _run(rig, 200, step=5)
    assert rig.api.tgvia().on is True, "две удачные пробы — подряд, пропуск сбивает счёт"


def test_the_section_removed_ends_the_bypass_episode_at_once(rig):
    """Раздел снят — линк к резерву с его таблицей и меткой снят скриптом, эпизод обхода кончился: ждущая заметка о
    нём снята, обхода больше нет, а боту сказано вернуться на прямой путь (его живые соединения иначе остались бы
    на снятом линке)."""
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    since = rig.api.tgvia().since
    before = len(rig.events.signalled)
    rig.api.section_put(None)
    assert rig.api.tgvia() is None
    assert [(s.name, dict(s.fields)) for s in rig.events.signalled[before:]] == [("sig_gateway_tg_path", {"via": False})]
    assert (f"gateway_tg_via:{since}", None) in rig.events.withdrawn, "заметка об обходе пережила снятие раздела"
    rig.put()
    assert rig.api.tgvia().on is False, "обход пережил снятие раздела"


def test_the_section_removed_without_a_bypass_gives_no_path_signal(rig):
    rig.put()
    rig.tick()
    before = len(rig.events.signalled)
    rig.api.section_put(None)
    assert rig.events.signalled[before:] == []


def test_the_uplink_endpoint_written_as_an_address_is_shown(rig):
    rig.put()
    rig.tick()
    _dead_uplink(rig, endpoint="192.0.2.50", is_ip=True)
    _run(rig, 60)
    assert rig.api.tgvia().uplink_ip == "192.0.2.50"


def test_the_bypass_marks_survive_a_new_document_and_a_restart(rig):
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    since = rig.api.tgvia().since
    rig.put(M.section(name="Alpha2"))
    assert rig.api.tgvia().on is True and rig.api.tgvia().since == since
    rig.restart()
    assert rig.api.tgvia().on is True and rig.api.tgvia().since == since
    _dead_uplink(rig)
    _run(rig, 60)
    assert rig.events.of(VIA) == [], "тот же эпизод после перезапуска сказан снова"


# ── живое рукопожатие аплинка ────────────────────────────────────────────────
def test_the_bypass_goes_on_after_its_term_of_silence_whatever_the_monitor_tick_says(rig):
    """Аплинк замолчал сразу после такта монитора: обход включается по живому рукопожатию через `TG_STALE_S`, а не
    через срок такта монитора сверху (факт такта всё это время — «свежее»)."""
    rig.put()
    rig.tick()
    hs = rig.clock.now().timestamp()
    rig.gw.reset("uplink_peer").answer_with(
        "uplink_peer", lambda: M.uplink_peer_fact(age=int(rig.clock.now().timestamp() - hs)))
    _run(rig, m.TG_STALE_S - m.TG_CHECK_S)
    assert rig.api.tgvia().on is False, "обход включился раньше срока молчания"
    rig.tick(m.TG_CHECK_S)
    assert rig.api.tgvia().on is True, "обход ждёт такта монитора, а не живого рукопожатия"
    assert rig.gw.calls_of("uplink_peer"), "рукопожатие аплинка не читалось живьём"


def test_the_bypass_goes_off_by_the_live_handshake_while_the_monitor_tick_still_says_stale(rig):
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    assert rig.api.tgvia().on is True
    rig.gw.reset("uplink_peer").answer("uplink_peer", M.uplink_peer_fact(age=10))   # факт такта — прежний, «старое»
    rig.net.uplink_answers = [True, True]
    _run(rig, 300)
    assert rig.api.tgvia().on is False, "выключение обхода ждёт такта монитора"


def test_an_unread_uplink_handshake_decides_nothing(rig):
    """Служба хоста не ответила на живое чтение — «не узнать»: обход не снимается и не включается."""
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    assert rig.api.tgvia().on is True
    rig.gw.reset("uplink_peer").refuse("uplink_peer", "unavailable", {"via": "core"})
    _run(rig, 300)
    assert rig.api.tgvia().on is True, "отказ чтения снял обход, как будто аплинка нет"


def test_without_an_uplink_the_bypass_goes_off(rig):
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    rig.gw.reset("uplink_peer").answer("uplink_peer", None)
    _run(rig, 30)
    assert rig.api.tgvia().on is False


def test_an_absent_uplink_interface_is_not_dead_and_not_gone(rig):
    """Аплинк назван, а интерфейса в ядре нет — не «молчит» (обход не включается) и не «аплинка нет» (не снимается)."""
    rig.put()
    rig.tick()
    rig.gw.reset("uplink_peer").answer("uplink_peer", M.uplink_peer_fact(age=None, handshake="absent"))
    _run(rig, 300)
    assert rig.api.tgvia().on is False
    _dead_uplink(rig)
    _run(rig, 60)
    rig.gw.reset("uplink_peer").answer("uplink_peer", M.uplink_peer_fact(age=None, handshake="absent"))
    _run(rig, 300)
    assert rig.api.tgvia().on is True


# ── перезапуск одного бота ───────────────────────────────────────────────────
def _connects(rig, n: int) -> None:
    rig.telegram.reset("adapter").answer("adapter", Adapter(on=True, number=1, handle="gw_bot", name="Gw", connects=n))


def test_a_bot_restarted_alone_gets_the_mark_again_at_once(rig):
    """Метка Bot API — сокетам юнита бота; бот перезапустился отдельно от агента (интерфейс подключился снова) —
    правило метки ставится заново на ближайшем такте, а не через `ASSERT_EVERY_S`; сигнала пути нет — путь тот же."""
    _connects(rig, 1)
    rig.put()
    rig.tick()
    _dead_uplink(rig)
    _run(rig, 60)
    assert rig.api.tgvia().on is True
    marks, signals = len(_tg_calls(rig)), list(_via(rig))
    rig.tick(5)
    assert len(_tg_calls(rig)) == marks, "метка ставится заново без повода"
    _connects(rig, 2)
    rig.tick(5)
    assert _tg_calls(rig)[marks:] == [True], "метка после перезапуска бота ждёт срока повтора"
    assert _via(rig) == signals, "перезапуск бота сменил путь"


def test_a_bot_restart_without_the_bypass_marks_nothing(rig):
    _connects(rig, 1)
    rig.put()
    _run(rig, 60)
    _connects(rig, 2)
    rig.tick(5)
    assert True not in _tg_calls(rig)
