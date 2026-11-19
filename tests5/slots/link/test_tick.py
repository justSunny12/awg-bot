"""Такт `slots.links` (II.9): принять линк с конфигом и без поднятого интерфейса (`link.slot_put(adopt)`), сверить
порт живого конфига с согласованным (событие `evt_gateway_link_port_changed_outside` — раз на ручной порт, вернули —
молча), убрать хвосты номеров без строки слота и без заявки (линк первого номера — на новые ключи, прочих — снят);
отказ чтения или шага службы хоста — «не узнать», а не «нет»; запись такта — час, сдвиг 20 %, будится `devices`.

Цена ошибки: линк, восстановленный из копии на пустом сервере, так и не встаёт — шлюз отрезан; поднимается
чужим адресом сервера в Endpoint — шлюз стучится мимо; на каждый такт одно и то же уведомление о ручном порте или,
наоборот, после возврата порта сервер просит «вернуть» ошибочный; отказ чтения конфигов принимается за «линков
нет», и такт снимает живые линки как хвосты; линк обвязки снимается целиком, и доступ через шлюзы падает у всех.
"""
from __future__ import annotations

from awgbot.agent.kernel.sched import Every
from awgbot.core.link.model import SlotLink

from .._make import FIRST_LINK, link_name, link_of
from ._make import down, hand_port, ifaces, link_steps, orphan_head, peers_fail, peers_heal, port_events


def _two(w):
    w.usable_slot(1)
    w.usable_slot(2)
    w.trail.clear()


# ── запись такта ─────────────────────────────────────────────────────────────

def test_the_links_tick_runs_hourly_with_a_fifth_of_jitter_and_wakes_on_devices(w):
    job = w.sched("slots").jobs["slots.links"]
    assert job.when == Every(3600) or (callable(job.when) and job.when() == Every(3600)), job.when
    assert job.jitter == 720, f"сдвиг такта линков {job.jitter} с — не 20 % часа"
    assert "devices" in job.wake, "уход записи устройства не будит уборку хвостов"


def test_a_commit_of_devices_wakes_the_links_tick(w):
    w.sched("slots").run_woken()
    w.admin_device("Pi9")
    assert "slots.links" in w.sched("slots").woken(), "запись устройств не разбудила такт линков"


# ── принять линк ─────────────────────────────────────────────────────────────

def test_a_link_with_a_config_and_no_interface_is_adopted(w):
    _two(w)
    down(w, link_name(2))
    w.tick("slots.links")
    adopted = [a for a in w.trail.of("link.slot_put") if a["step"] == "adopt"]
    assert ifaces(adopted) == [link_name(2)], "принят не тот линк или поднятый"
    link, port, cidr = link_of(2)
    got: SlotLink = adopted[0]["link"]
    assert (got.iface, got.port, got.net) == (link, port, cidr), "линк принят не по строке слота"


def test_the_adopted_link_points_the_gateway_to_the_own_address_of_the_server_now(w):
    """Endpoint шлюзовой стороны — собственный адрес сервера на момент вызова, а не запомненный."""
    _two(w)
    down(w, FIRST_LINK)
    w.low.own_host = "198.51.100.20"
    w.tick("slots.links")
    got = [a["link"] for a in w.trail.of("link.slot_put") if a["step"] == "adopt"]
    assert [l.endpoint_host for l in got] == ["198.51.100.20"], "Endpoint не по нынешнему собственному адресу"
    assert got[0].keepalive == "25", "keepalive шлюзовой стороны не из настройки конфигов"


def test_raised_links_are_not_touched(w):
    _two(w)
    w.tick("slots.links")
    assert link_steps(w) == [], f"такт тронул поднятые линки: {link_steps(w)}"


def test_a_link_that_did_not_come_up_is_adopted_again_on_the_next_tick(w):
    """Принимается на каждом проходе, пока не встанет (правило 4)."""
    _two(w)
    down(w, link_name(2))
    w.tick("slots.links")
    w.tick("slots.links")
    assert ifaces([a for a in w.trail.of("link.slot_put") if a["step"] == "adopt"]) == [link_name(2)] * 2


def test_a_refused_adopt_is_tried_again_and_touches_no_other_link(w):
    _two(w)
    down(w, FIRST_LINK, link_name(2))
    w.host_refuse("link.slot_put", "failed", why="exit")
    w.tick("slots.links")
    first = ifaces([a for a in w.trail.of("link.slot_put") if a["step"] == "adopt"])
    assert sorted(first) == sorted([FIRST_LINK, link_name(2)]), "отказ одного линка остановил приём другого"
    w.host_heal("link.slot_put")
    w.trail.clear()
    w.tick("slots.links")
    assert sorted(ifaces(w.trail.of("link.slot_put"))) == sorted([FIRST_LINK, link_name(2)]), \
        "после отказа приём не повторён"
    assert [s.id for s in w.slots.list()] == [1, 2], "отказ шага линка снял слот"


def test_a_busy_host_keeps_everything_for_the_next_tick(w):
    _two(w)
    down(w, link_name(2))
    w.host_refuse("link.slot_put", "busy", why="lock")
    w.tick("slots.links")
    assert [s.id for s in w.slots.list()] == [1, 2]
    assert not [n for n, _ in link_steps(w) if n in ("link.slot_rollback", "link.slot_reset")], \
        "занятая служба хоста — повод снять линк"


def test_a_slot_of_another_line_has_its_link_adopted_too(w):
    """«Голая карточка» держит линк: `slots.links` принимает его, как любой (II.12)."""
    w.usable_slot(1)
    w.transfer_slot(2)
    w.trail.clear()
    down(w, link_name(2))
    w.tick("slots.links")
    assert ifaces([a for a in w.trail.of("link.slot_put") if a["step"] == "adopt"]) == [link_name(2)]
    assert not [n for n, _ in link_steps(w) if n == "link.slot_rollback"], "линк шлюза чужой линии снят"


# ── порт, сменённый руками ───────────────────────────────────────────────────

def test_a_port_changed_by_hand_is_told_once_and_the_slot_keeps_the_agreed_one(w):
    _two(w)
    _, agreed, _ = link_of(1)
    hand_port(w, 1, 8444)
    w.tick("slots.links")
    w.tick("slots.links")
    assert port_events(w) == [(1, 8444, agreed, FIRST_LINK)], "о ручном порте сказано не один раз"
    assert w.slots.link(1).port == agreed, "слот подхватил ручной порт"
    assert w.trail.of("filter.refresh") == [], "файервол перерисован под ручной порт"
    assert not [n for n, _ in link_steps(w)], "такт сам переписал линк под ручной порт"


def test_another_hand_port_is_told_again(w):
    _two(w)
    _, agreed, _ = link_of(2)
    hand_port(w, 2, 8444)
    w.tick("slots.links")
    hand_port(w, 2, 9443)
    w.tick("slots.links")
    assert port_events(w) == [(2, 8444, agreed, link_name(2)), (2, 9443, agreed, link_name(2))]


def test_putting_the_port_back_is_silent_and_the_same_hand_port_later_is_told_again(w):
    """Вернули порт как просили — ни «верни обратно», ни другого слова; отметка снята: тот же ручной порт ещё раз
    — снова событие."""
    _two(w)
    _, agreed, _ = link_of(1)
    hand_port(w, 1, 8444)
    w.tick("slots.links")
    hand_port(w, 1, agreed)
    w.tick("slots.links")
    assert len(port_events(w)) == 1, "возврат порта дал событие"
    hand_port(w, 1, 8444)
    w.tick("slots.links")
    assert port_events(w) == [(1, 8444, agreed, FIRST_LINK)] * 2, "метка ручного порта не снята после возврата"


def test_the_agreed_port_says_nothing(w):
    _two(w)
    w.tick("slots.links")
    w.tick("slots.links")
    assert port_events(w) == []


def test_an_unread_config_says_nothing_about_ports_and_takes_no_link(w):
    """`peers.heads` отказал: «конфигов не узнать» — не «конфигов нет»: ни события, ни приёма, ни снятия хвостов."""
    _two(w)
    hand_port(w, 1, 8444)
    peers_fail(w, "heads")
    w.tick("slots.links")
    assert port_events(w) == [], "отказ чтения конфигов дал событие о порте"
    assert link_steps(w) == [], f"отказ чтения конфигов повёл к шагам линка: {link_steps(w)}"
    peers_heal(w, "heads")
    w.tick("slots.links")
    assert len(port_events(w)) == 1, "после отказа чтения ручной порт так и не замечен"


def test_a_slot_of_another_line_has_its_port_checked_as_any(w):
    w.usable_slot(1)
    w.transfer_slot(2)
    w.trail.clear()
    _, agreed, _ = link_of(2)
    hand_port(w, 2, 8444)
    w.tick("slots.links")
    assert port_events(w) == [(2, 8444, agreed, link_name(2))]


# ── хвосты ───────────────────────────────────────────────────────────────────

def test_a_link_config_without_a_slot_row_is_a_tail_and_is_taken_down(w):
    w.usable_slot(1)
    orphan_head(w, 2)
    w.trail.clear()
    w.tick("slots.links")
    assert link_steps(w) == [("link.slot_rollback", link_name(2))], "хвост номера 2 не снят или тронут чужой"
    assert [s.id for s in w.slots.list()] == [1]


def test_a_tail_on_the_first_number_keeps_the_base_link_on_new_keys(w):
    """Линк первого номера — линк обвязки маршрутизации: остаётся, прежний шлюз от него отрезан."""
    w.usable_slot(2)
    orphan_head(w, 1)
    w.trail.clear()
    w.tick("slots.links")
    assert ("link.slot_reset", FIRST_LINK) in link_steps(w), "хвост линка обвязки не перевыпущен"
    assert ("link.slot_rollback", FIRST_LINK) not in link_steps(w), "линк обвязки снят целиком"


def test_a_tail_token_goes_with_the_tail(w):
    w.usable_slot(1)
    w.token_put(3)
    w.trail.clear()
    w.tick("slots.links")
    assert w.slots.bot(3).token is False, "токен бота без слота остался в секретах"
    assert w.slots.bot(1).token is False


def test_a_refused_tail_step_keeps_the_number_busy_and_is_tried_again(w):
    w.usable_slot(1)
    orphan_head(w, 2)
    w.host_refuse("link.slot_rollback", "failed", why="exit")
    w.tick("slots.links")
    assert w.slots.join_peek() != 2, "номер с неубранным линком выдан новому шлюзу"
    w.host_heal("link.slot_rollback")
    w.trail.clear()
    w.tick("slots.links")
    assert link_steps(w) == [("link.slot_rollback", link_name(2))], "после отказа хвост не убирается"
    assert w.slots.join_peek() == 2


def test_a_live_slot_is_never_a_tail(w):
    _two(w)
    w.token_put(2)
    w.tick("slots.links")
    w.tick("slots.links")
    assert link_steps(w) == [], "такт принял живой слот за хвост"
    assert w.slots.bot(2).token is True, "токен живого слота убран как хвост"
