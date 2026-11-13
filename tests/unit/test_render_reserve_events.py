"""Шаблоны событий пары серверов (`render/reserve/events`): переезд и возврат,
связь пары, канал Telegram.

Шаблон тройки на образце каталога даёт ровно то, что прежняя функция слов на
тех же значениях: прежние места выпуска шлют прежние слова, очередь событий —
слова шаблона, и они не должны разойтись. Прежняя функция берёт пояс показа в
момент вызова, шаблон — у адресата (`Shown.tz`): при одном поясе — одни байты.
Слова, переехавшие из бота и из модулей РФ-доступа, на прежнем пути — те же.
Причины, которые прежнее место выпуска пишет строкой, а событие называет
вариантом, совпадают со строкой места.

Цена ошибки: администратор, переведённый на очередь событий, получил бы не те
слова, что сегодня (другое число, потерянная просьба сменить запись, чужое
экранирование имени), и это заметили бы только на живом переезде.
"""
from __future__ import annotations

import inspect
import types
from datetime import timedelta, timezone

import pytest

from awgbot.agent.reserve.move import inbound, outbound_move, outbound_return
from awgbot.agent.reserve.rfpeer import offer, slot
from awgbot.bot.texts.reserve import guest as gt
from awgbot.bot.texts.reserve import notices as bn
from awgbot.domain.notices import reserve as rn
from awgbot.domain.notices import reserve_keep as rk
from awgbot.domain.notices import reserve_move as rm
from awgbot.domain.notices import reserve_pult as rp
from awgbot.domain.services.reserve import screen
from awgbot.proto import events as ev
from awgbot.proto import events_load
from awgbot.render import events as rev
from awgbot.render import moment
from awgbot.render.reserve.events import words
from awgbot.util import timeutil

pytestmark = pytest.mark.unit

TZ = timezone(timedelta(hours=5))
AREA = ("evt_reserveSwitch_", "evt_reservePair_", "evt_channel_")
NAMES = ("A <b>&\"'", "", "Beta")


def _f(sample: dict, name: str) -> str:
    value = sample.get(name)
    return "" if value is None else str(value)


def _gw(sample: dict) -> str:
    return str(sample["gateway"]["name"])


def _report(x: dict) -> dict:
    return {"clients": x["profiles"], "devices": x["devices"], "extensions": x["extensions"], "blocks": x["blocks"],
            "lost": list(x["lost"])}


def _traffic(x: dict) -> str:
    return words.traffic(int(x["up"]), int(x["down"]))


def _guest(reason: str):
    return lambda x: gt.moved_here({"reason": reason, "own_name": x["me"], "name": x["peer"], "since": x["since"]})


def _return_failed(final: bool):
    return lambda x: rn.return_failed(x["peer"], {"why": x["reason"]}, final=final)


# (событие, вариант) → прежняя функция слов на значениях образца
OLD = {
    (ev.evt_reservePair_admin_changed, ""): lambda x: rn.peer_admin_changed(x["peer"]),
    (ev.evt_reservePair_admin_clash, ""): lambda x: rn.peer_admin_clash(x["peer"]),
    (ev.evt_reservePair_direction_off, ""): lambda x: rn.direction_off(x["peer"], x["reason"]),
    (ev.evt_reservePair_direction_on, ""): lambda x: rn.direction_on(x["peer"]),
    (ev.evt_reservePair_gateway_link_down, ""): lambda x: rn.gateway_reserve_down(_gw(x), x["peer"], x["since"]),
    (ev.evt_reservePair_gateway_link_up, ""): lambda x: rn.gateway_reserve_up(_gw(x), x["peer"]),
    (ev.evt_reservePair_gateways_all_down, ""): lambda x: rn.gateways_reserve_all_down(x["peer"], x["since"]),
    (ev.evt_reservePair_own_address_differs, "pair"): lambda x: rn.own_address_differs(x["peer"], x["seen"], x["own"]),
    (ev.evt_reservePair_own_address_differs, "gateway"):
        lambda x: rn.own_address_differs_gateway(_gw(x), x["seen"], x["own"]),
    (ev.evt_reservePair_paired, ""): lambda x: bn.linked(x["peer"], x["bot"]),
    (ev.evt_reservePair_peer_address_changed, ""): lambda x: rn.peer_address_changed(x["peer"], x["addr"]),
    (ev.evt_reservePair_peer_down, ""): lambda x: rn.peer_down(x["peer"], x["since"]),
    (ev.evt_reservePair_peer_up, ""): lambda x: rn.peer_up(x["peer"]),
    (ev.evt_reservePair_same_base, ""): lambda x: rn.pair_same_base(x["peer"]),
    (ev.evt_reservePair_unconfirmed, ""): lambda x: rn.pair_unconfirmed(x["peer"]),
    (ev.evt_reservePair_unpaired, ""): lambda x: rn.peer_unpaired(x["peer"]),
    (ev.evt_reservePair_zone_tools_failed, ""): lambda x: rn.zone_tools_failed(x["reason"]),

    (ev.evt_reserveSwitch_dns_record_anomaly, "missing"): lambda x: rn.record_missing(x["record"]),
    (ev.evt_reserveSwitch_dns_record_anomaly, "multiple"): lambda x: rn.record_multi(x["record"], list(x["addrs"])),
    (ev.evt_reserveSwitch_dns_record_anomaly, "foreign"): lambda x: rn.record_foreign(x["record"], x["address"]),
    (ev.evt_reserveSwitch_dns_record_back, ""):
        lambda x: rk.record_back(x["peer"], x["record"], x["address"], x["reason"]),
    (ev.evt_reserveSwitch_dns_record_change_failed, "provider_refused"):
        lambda x: rn.record_not_changed(x["record"], x["reason"], x["address"]),
    (ev.evt_reserveSwitch_dns_record_change_failed, "own_address_unknown"):
        lambda x: rn.record_own_unknown(x["record"], x["host"]),
    (ev.evt_reserveSwitch_dns_record_change_failed, "fact_timeout"):
        lambda x: rn.record_not_changed(x["record"], words.fact_timeout(x["waited"]), x["address"]),
    (ev.evt_reserveSwitch_dns_record_change_failed, "manual"):
        lambda x: rn.record_not_changed(x["record"], words.MANUAL_RECORD, x["address"]),
    (ev.evt_reserveSwitch_dns_record_confirmed, ""):
        lambda x: rk.record_confirmed(x["peer"], x["record"], x["address"]),
    (ev.evt_reserveSwitch_dns_record_manual_needed, "back"):
        lambda x: rn.record_manual_needed(x["record"], x["address"], back=True),
    (ev.evt_reserveSwitch_dns_record_manual_needed, "move"):
        lambda x: rn.record_manual_needed(x["record"], x["address"], back=False),
    (ev.evt_reserveSwitch_dns_record_unconfirmed, ""):
        lambda x: rk.record_unknown(x["peer"], x["record"], x["address"], max(1, x["limit"] // 60), x["reason"]),
    (ev.evt_reserveSwitch_dns_token_rotation_needed, ""): lambda x: rn.dns_token_rotate(x["peer"]),
    (ev.evt_reserveSwitch_forced_without_merge, ""): lambda x: rn.forced_no_merge(x["peer"]),
    (ev.evt_reserveSwitch_forced_home, "journal"): lambda x: rn.forced_home(x["peer"], True, x.get("record_here") is not False),
    (ev.evt_reserveSwitch_forced_home, "replica"): lambda x: rn.forced_home(x["peer"], False, x.get("record_here") is not False),
    (ev.evt_reserveSwitch_dns_record_manual_needed, "forced"): lambda x: rn.record_manual_forced(
        x["record"], x.get("own") or "", x.get("current") or ""),
    (ev.evt_reserveSwitch_guest_took_over, "rf"): _guest("rf"),
    (ev.evt_reserveSwitch_guest_took_over, "code"): _guest("code"),
    (ev.evt_reserveSwitch_guest_took_over, "dead"): _guest("dead"),
    (ev.evt_reserveSwitch_hosting_ended, ""): lambda x: rn.hosting_ended(x["peer"], _traffic(x)),
    (ev.evt_reserveSwitch_hosting_failed, "zone_gone"): lambda x: rn.hosting_failed(x["peer"], words.ZONE_GONE),
    (ev.evt_reserveSwitch_hosting_failed, "blocked"): lambda x: rn.hosting_failed(x["peer"], x["reason"]),
    (ev.evt_reserveSwitch_hosting_failed, "launch_failed"): lambda x: rn.hosting_failed(x["peer"], x["reason"]),
    (ev.evt_reserveSwitch_hosting_failed, "aborted"): lambda x: rn.hosting_failed(x["peer"], x["reason"]),
    (ev.evt_reserveSwitch_hosting_refused, ""): lambda x: rn.hosting_refused(x["peer"], x["reason"]),
    **{(ev.evt_reserveSwitch_hosting_started, k): (lambda k: lambda x: rn.hosting_started(x["peer"], k, x["since"], ""))(k)
       for k in ("button", "rf", "code", "dead")},
    **{(ev.evt_reserveSwitch_kept, k): (lambda k: lambda x: rk.kept(x["peer"], k, x["reason"]))(k)
       for k in ("relaunch", "record", "serve")},
    (ev.evt_reserveSwitch_move_failed, "released"): lambda x: rn.move_failed(x["peer"], x["reason"], released=True),
    (ev.evt_reserveSwitch_move_failed, "not_released"):
        lambda x: rn.move_failed(x["peer"], x["reason"], released=False),
    **{(ev.evt_reserveSwitch_moved, k): (lambda k: lambda x: rn.moved_to_reserve(
        x["peer"], k, x["since"], dead_since=_f(x, "down_since"), reserve_ip=_f(x, "address")))(k)
       for k in ("button", "rf", "code", "dead")},
    **{(ev.evt_reserveSwitch_peer_kept, k): (lambda k: lambda x: rk.peer_kept(x["peer"], k, x["reason"]))(k)
       for k in ("relaunch", "record", "serve", "tg")},
    (ev.evt_reserveSwitch_peer_kept, "other"): lambda x: rk.peer_kept(x["peer"], "DUMMY-kind", x["reason"]),
    (ev.evt_reserveSwitch_primary_back, "auto"): lambda x: rn.primary_back(auto=True),
    (ev.evt_reserveSwitch_primary_back, "manual"): lambda x: rn.primary_back(auto=False),
    (ev.evt_reserveSwitch_return_failed, "retry"): _return_failed(False),
    (ev.evt_reserveSwitch_return_failed, "final"): _return_failed(True),
    (ev.evt_reserveSwitch_return_resumed, "with_bot"): lambda x: rn.return_resumed(x["peer"], bot=True),
    (ev.evt_reserveSwitch_return_resumed, "vpn_only"): lambda x: rn.return_resumed(x["peer"], bot=False),
    (ev.evt_reserveSwitch_returned, ""): lambda x: rn.returned_home(x["peer"], _report(x), _traffic(x)),
    (ev.evt_reserveSwitch_rf_peer_done, ""): lambda x: rn.rf_peer_done(x["peer"], x["up"], x["down"]),
    (ev.evt_reserveSwitch_rf_peer_in_use, ""): lambda x: rn.rf_peer_use(x["peer"], x["since"]),
    (ev.evt_reserveSwitch_rf_transit_back, ""): lambda x: rn.rf_transit_back(x["peer"], _gw(x), x["label"]),
    (ev.evt_reserveSwitch_rf_transit_lost, ""):
        lambda x: rn.rf_transit_lost(x["peer"], slot.lost_why(x["reason"], x["peer"])),
    (ev.evt_reserveSwitch_rf_transit_on, ""): lambda x: rn.rf_transit_on(x["peer"], x["since"], x["until"]),
    (ev.evt_reserveSwitch_user_moved, "rf"): lambda x: rn.client_moved(rf=True),
    (ev.evt_reserveSwitch_user_moved, "plain"): lambda x: rn.client_moved(rf=False),
    (ev.evt_reserveSwitch_user_returned, ""): lambda x: rm.client_returned(x["until"]),

    (ev.evt_channel_at_primary, ""): lambda x: rp.pult_at_primary(x["peer"]),
    (ev.evt_channel_foreign_owner, ""): lambda x: rn.webhook_foreign_reserve(x["peer"]),
    (ev.evt_channel_guest_not_answering, ""): lambda x: rn.hosting_without_bot(x["peer"], x["reason"]),
    (ev.evt_channel_guest_webhook_restored, ""): lambda x: gt.webhook_restored(x["peer"]),
    (ev.evt_channel_guest_webhook_stalled, ""): lambda x: gt.webhook_stalled(x["peer"], x["since"], x["reason"]),
    (ev.evt_channel_handed, ""): lambda x: rp.pult_handed(x["peer"]),
    (ev.evt_channel_pool_core_lost, ""): lambda x: rn.tg_pool_core_lost(x["prefix"]),
    (ev.evt_channel_pool_ok, ""): lambda x: rn.tg_pool_ok(),
    (ev.evt_channel_pool_stale, ""): lambda x: rn.tg_pool_stale(x["since"]),
    (ev.evt_channel_reserve_hold_removed, ""): lambda x: rn.webhook_stuck_removed(x["peer"]),
    (ev.evt_channel_take_stuck, ""): lambda x: rn.take_tg_stuck(x["peer"]),
    (ev.evt_channel_taken, ""): lambda x: rp.pult_taken(x["peer"], x["after"] // 60),
    (ev.evt_channel_webhook_restored, ""): lambda x: rn.webhook_restored_reserve(x["peer"]),
    (ev.evt_channel_webhook_stalled, ""):
        lambda x: rn.webhook_stalled_reserve(x["peer"], x["since"], x["reason"], x["port"]),
}


def _area() -> list[tuple[str, str, str]]:
    """Тройки области, у которых есть шаблон."""
    return sorted(t for t in rev.registered() if t[0].startswith(AREA))


@pytest.fixture
def shown_zone(monkeypatch):
    """Пояс показа прежнего пути — тот же, что у адресата шаблона; «сейчас» прежнего
    пути — момент возврата из образца (шаблон берёт текущий год по нему)."""
    monkeypatch.setattr(timeutil, "TZ", TZ)
    returned = events_load.catalog()[ev.evt_reserveSwitch_user_returned].sample()["returned_at"]
    monkeypatch.setattr(timeutil, "now", lambda: moment.parse_iso(str(returned), TZ))


def test_every_template_of_the_area_has_its_old_function():
    triples = _area()
    assert triples and {(k, v) for k, v, _role in triples} == set(OLD)


@pytest.mark.parametrize("key", _area(), ids=lambda t: ".".join(x for x in t if x))
def test_the_template_gives_the_old_words_on_the_sample(shown_zone, key):
    kind, variant, role = key
    sample = events_load.catalog()[kind].sample(variant)
    got = rev.registered()[key].marked(sample, TZ)
    assert got == OLD[(kind, variant)](sample)
    assert got.strip()


@pytest.mark.parametrize("name", NAMES)
def test_the_words_from_the_bot_layer_are_the_same_on_the_old_path(monkeypatch, name):
    monkeypatch.setattr(timeutil, "TZ", TZ)
    since = "2026-11-15T22:30:00+03:00"
    for reason in ("button", "rf", "code", "dead", "nogw", ""):
        d = {"reason": reason, "own_name": name, "name": name[::-1], "since": since}
        assert gt.moved_here(d) == words.moved_here(d, tz=TZ)
    assert gt.moved_here({"reason": "rf"}) == words.moved_here({"reason": "rf"}, tz=TZ)
    assert gt.webhook_stalled(name, since, name) == words.webhook_stalled(name, since, name, tz=TZ)
    assert gt.webhook_stalled(name, "", "") == words.webhook_stalled(name, "", "", tz=TZ)
    assert gt.webhook_restored(name) == words.webhook_restored(name)
    assert bn.linked(name, name) == words.linked(name, name)


def test_the_names_from_the_bot_layer_keep_the_bot_escaping():
    """Имя из бота экранируется вместе с кавычками — как до переезда слов."""
    assert "&quot;" in words.webhook_restored('A"') and "&quot;" not in rn.peer_up('A"')


@pytest.mark.parametrize("code", ["off", "no_gw", "rt_off", "down", "peer", "link", "unpaired", "unknown", ""])
def test_the_rf_reasons_are_the_same_on_the_old_paths(code):
    for peer in NAMES:
        assert slot.lost_why(code, peer) == words.lost_why(code, peer)
        assert offer.why_words(peer) == words.why_words(peer)


def test_a_reason_named_by_the_variant_is_the_string_of_the_old_place():
    """Причину, которую место выпуска пишет строкой, событие называет вариантом: слова
    варианта — та же строка, что у места."""
    assert repr(words.ZONE_GONE) in inspect.getsource(inbound).replace('"', "'")
    assert repr(words.MANUAL_RECORD) in inspect.getsource(outbound_move).replace('"', "'")
    # срок ожидания факта место называет полем события, а не строкой: слова — шаблона по этому полю
    assert '"fact_timeout"' in inspect.getsource(outbound_return) \
        and '"waited": RECORD_WAIT_S' in inspect.getsource(outbound_return)


@pytest.mark.parametrize("tx,rx", [(0, 0), (1, 0), (0, 5 << 30), (3 << 40, 7 << 20)])
def test_the_traffic_words_are_those_of_the_reserve_card(tx, rx):
    month = timeutil.now().strftime("%Y-%m")
    host = types.SimpleNamespace(rsv_get=lambda key: {"out": {"month": month, "rx": rx, "tx": tx}})
    assert (screen._reserve_traffic_view(host).get("out") or "") == words.traffic(tx, rx)


def test_the_return_failure_in_words_reads_as_the_old_one():
    """Отказ слияния не договором — словами исключения (поле error), договором — кодом."""
    sample = events_load.catalog()[ev.evt_reserveSwitch_return_failed].sample("retry")
    tpl = rev.registered()[(ev.evt_reserveSwitch_return_failed, "retry", "admin")]
    bare = {k: v for k, v in sample.items() if k != "reason"}
    assert tpl.marked(bare, TZ) == rn.return_failed(sample["peer"], sample["error"])


def test_a_move_without_the_down_moment_and_the_address_reads_as_the_old_one(shown_zone):
    sample = events_load.catalog()[ev.evt_reserveSwitch_moved].sample("rf")
    tpl = rev.registered()[(ev.evt_reserveSwitch_moved, "rf", "admin")]
    bare = {"peer": sample["peer"], "since": sample["since"]}
    assert tpl.marked(bare, TZ) == rn.moved_to_reserve(sample["peer"], "rf", sample["since"])


def test_the_return_without_a_replica_carries_the_loss_lines_as_the_place_joins_them(shown_zone):
    """Место выпуска клеит к словам «вернулся пустым» строки потерь через пустую строку — шаблон так же."""
    from awgbot.render.reserve import tail as rt
    lost = [rt.jrn_mine_lost("Beta", 4, 9)]
    shown = rev.registered()[(ev.evt_reserveSwitch_forced_without_merge, "", "admin")]
    assert shown.marked({"peer": "Beta", "lost": lost}, TZ) == "\n\n".join([rn.forced_no_merge("Beta"), *lost])
    assert shown.marked({"peer": "Beta"}, TZ) == rn.forced_no_merge("Beta")
