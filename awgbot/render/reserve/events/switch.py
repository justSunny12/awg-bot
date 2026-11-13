"""switch.py — шаблоны событий переезда и возврата (`reserveSwitch`): приём у
резерва и переезд у основы, итоги возврата, возврат без резерва, запись DNS,
РФ-доступ через второй сервер, пользователям «переподключи VPN».

Слова по варианту (вид переезда, «отпустил ли профили», возврат или
переезд) — своим шаблоном на вариант: шаблон варианта несёт его слово
постоянным, ветвления по варианту внутри нет."""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render import moment
from awgbot.render.events import Shown, TemplateFn, template
from awgbot.render.reserve import keep, move, rf

from . import words
from .fields import number, ref_name, text, texts


# ── запись DNS ───────────────────────────────────────────────────────────────

@template(ev.evt_reserveSwitch_dns_record_anomaly, variants=["missing"])
def _record_missing(s: Shown) -> str:
    return move.record_missing(text(s, "record"))


@template(ev.evt_reserveSwitch_dns_record_anomaly, variants=["multiple"])
def _record_multiple(s: Shown) -> str:
    return move.record_multi(text(s, "record"), texts(s, "addrs"))


@template(ev.evt_reserveSwitch_dns_record_anomaly, variants=["foreign"])
def _record_foreign(s: Shown) -> str:
    return move.record_foreign(text(s, "record"), text(s, "address"))


@template(ev.evt_reserveSwitch_dns_record_back)
def _record_back(s: Shown) -> str:
    return keep.record_back(text(s, "peer"), text(s, "record"), text(s, "address"), text(s, "reason"))


@template(ev.evt_reserveSwitch_dns_record_change_failed, variants=["provider_refused"])
def _record_refused(s: Shown) -> str:
    return move.record_not_changed(text(s, "record"), text(s, "reason"), text(s, "address"))


@template(ev.evt_reserveSwitch_dns_record_change_failed, variants=["own_address_unknown"])
def _record_own_unknown(s: Shown) -> str:
    return move.record_own_unknown(text(s, "record"), text(s, "host"))


@template(ev.evt_reserveSwitch_dns_record_change_failed, variants=["fact_timeout"])
def _record_fact_timeout(s: Shown) -> str:
    return move.record_not_changed(text(s, "record"), words.fact_timeout(number(s, "waited")), text(s, "address"))


@template(ev.evt_reserveSwitch_dns_record_change_failed, variants=["manual"])
def _record_manual(s: Shown) -> str:
    return move.record_not_changed(text(s, "record"), words.MANUAL_RECORD, text(s, "address"))


@template(ev.evt_reserveSwitch_dns_record_confirmed)
def _record_confirmed(s: Shown) -> str:
    return keep.record_confirmed(text(s, "peer"), text(s, "record"), text(s, "address"))


def _manual_needed(back: bool) -> TemplateFn:
    def shown(s: Shown) -> str:
        return move.record_manual_needed(text(s, "record"), text(s, "address"), back=back)
    return shown


template(ev.evt_reserveSwitch_dns_record_manual_needed, variants=["back"])(_manual_needed(True))
template(ev.evt_reserveSwitch_dns_record_manual_needed, variants=["move"])(_manual_needed(False))


@template(ev.evt_reserveSwitch_dns_record_unconfirmed)
def _record_unconfirmed(s: Shown) -> str:
    return keep.record_unknown(text(s, "peer"), text(s, "record"), text(s, "address"),
                               max(1, number(s, "limit") // 60), text(s, "reason"))


@template(ev.evt_reserveSwitch_dns_token_rotation_needed)
def _token_rotation(s: Shown) -> str:
    return move.dns_token_rotate(text(s, "peer"))


# ── приём у резерва ──────────────────────────────────────────────────────────

def _started(kind: str) -> TemplateFn:
    def shown(s: Shown) -> str:
        return move.hosting_started(text(s, "peer"), kind, text(s, "since"), tz=s.tz)
    return shown


for _kind in ("button", "rf", "code", "dead"):
    template(ev.evt_reserveSwitch_hosting_started, variants=[_kind])(_started(_kind))


@template(ev.evt_reserveSwitch_hosting_ended)
def _hosting_ended(s: Shown) -> str:
    return move.hosting_ended(text(s, "peer"), words.traffic(number(s, "up"), number(s, "down")))


@template(ev.evt_reserveSwitch_hosting_failed, variants=["zone_gone"])
def _hosting_zone_gone(s: Shown) -> str:
    return move.hosting_failed(text(s, "peer"), words.ZONE_GONE)


@template(ev.evt_reserveSwitch_hosting_failed, variants=["blocked", "launch_failed", "aborted"])
def _hosting_failed(s: Shown) -> str:
    return move.hosting_failed(text(s, "peer"), text(s, "reason"))


@template(ev.evt_reserveSwitch_hosting_refused)
def _hosting_refused(s: Shown) -> str:
    return move.hosting_refused(text(s, "peer"), text(s, "reason"))


def _kept(kind: str) -> TemplateFn:
    def shown(s: Shown) -> str:
        return keep.kept(text(s, "peer"), kind, text(s, "reason"))
    return shown


for _kind in ("relaunch", "record", "serve"):
    template(ev.evt_reserveSwitch_kept, variants=[_kind])(_kept(_kind))


def _resumed(bot: bool) -> TemplateFn:
    def shown(s: Shown) -> str:
        return move.return_resumed(text(s, "peer"), bot=bot)
    return shown


template(ev.evt_reserveSwitch_return_resumed, variants=["with_bot"])(_resumed(True))
template(ev.evt_reserveSwitch_return_resumed, variants=["vpn_only"])(_resumed(False))


# ── переезд у основы ─────────────────────────────────────────────────────────

def _moved(kind: str) -> TemplateFn:
    def shown(s: Shown) -> str:
        return move.moved_to_reserve(text(s, "peer"), kind, text(s, "since"), text(s, "down_since"),
                                     text(s, "address"), tz=s.tz)
    return shown


for _kind in ("button", "rf", "code", "dead"):
    template(ev.evt_reserveSwitch_moved, variants=[_kind])(_moved(_kind))


def _move_failed(released: bool) -> TemplateFn:
    def shown(s: Shown) -> str:
        return move.move_failed(text(s, "peer"), text(s, "reason"), released=released)
    return shown


template(ev.evt_reserveSwitch_move_failed, variants=["released"])(_move_failed(True))
template(ev.evt_reserveSwitch_move_failed, variants=["not_released"])(_move_failed(False))


def _peer_kept(kind: str) -> TemplateFn:
    def shown(s: Shown) -> str:
        return keep.peer_kept(text(s, "peer"), kind, text(s, "reason"))
    return shown


for _kind in ("relaunch", "record", "serve", "tg"):
    template(ev.evt_reserveSwitch_peer_kept, variants=[_kind])(_peer_kept(_kind))
template(ev.evt_reserveSwitch_peer_kept, variants=["other"])(_peer_kept(""))   # вид не из перечня — общие слова


def _guest_took_over(reason: str) -> TemplateFn:
    def shown(s: Shown) -> str:
        return words.moved_here({"reason": reason, "own_name": text(s, "me"), "name": text(s, "peer"),
                                 "since": text(s, "since")}, tz=s.tz)
    return shown


for _kind in ("rf", "code", "dead"):
    template(ev.evt_reserveSwitch_guest_took_over, variants=[_kind])(_guest_took_over(_kind))


def _primary_back(auto: bool) -> TemplateFn:
    def shown(s: Shown) -> str:
        return move.primary_back(auto)
    return shown


template(ev.evt_reserveSwitch_primary_back, variants=["auto"])(_primary_back(True))
template(ev.evt_reserveSwitch_primary_back, variants=["manual"])(_primary_back(False))


# ── возврат ──────────────────────────────────────────────────────────────────

def _return_failed(final: bool) -> TemplateFn:
    def shown(s: Shown) -> str:
        code = text(s, "reason")
        # отказ договора слияния — кодом (слова по коду у текста), прочий — словами исключения
        return move.return_failed(text(s, "peer"), {"why": code} if code else text(s, "error"), final=final)
    return shown


template(ev.evt_reserveSwitch_return_failed, variants=["retry"])(_return_failed(False))
template(ev.evt_reserveSwitch_return_failed, variants=["final"])(_return_failed(True))


@template(ev.evt_reserveSwitch_returned)
def _returned(s: Shown) -> str:
    report = {"clients": number(s, "profiles"), "devices": number(s, "devices"),
              "extensions": number(s, "extensions"), "blocks": number(s, "blocks"), "lost": texts(s, "lost")}
    return move.returned_home(text(s, "peer"), report, words.traffic(number(s, "up"), number(s, "down")))


@template(ev.evt_reserveSwitch_forced_without_merge)
def _forced_without_merge(s: Shown) -> str:
    # строки потерь — через пустую строку, как в итоге возврата
    return "\n\n".join([move.forced_no_merge(text(s, "peer")), *texts(s, "lost")])


# ── РФ-доступ через второй сервер ────────────────────────────────────────────

@template(ev.evt_reserveSwitch_rf_peer_done)
def _rf_peer_done(s: Shown) -> str:
    return rf.rf_peer_done(text(s, "peer"), number(s, "up"), number(s, "down"))


@template(ev.evt_reserveSwitch_rf_peer_in_use)
def _rf_peer_in_use(s: Shown) -> str:
    return rf.rf_peer_use(text(s, "peer"), text(s, "since"), tz=s.tz)


@template(ev.evt_reserveSwitch_rf_transit_back)
def _rf_transit_back(s: Shown) -> str:
    return rf.rf_transit_back(text(s, "peer"), ref_name(s, "gateway"), text(s, "label"))


@template(ev.evt_reserveSwitch_rf_transit_lost)
def _rf_transit_lost(s: Shown) -> str:
    return rf.rf_transit_lost(text(s, "peer"), words.lost_why(text(s, "reason"), text(s, "peer")))


@template(ev.evt_reserveSwitch_rf_transit_on)
def _rf_transit_on(s: Shown) -> str:
    return rf.rf_transit_on(text(s, "peer"), text(s, "since"), text(s, "until"), tz=s.tz)


# ── пользователям ────────────────────────────────────────────────────────────

def _user_moved(via_rf: bool) -> TemplateFn:
    def shown(s: Shown) -> str:
        return move.client_moved(rf=via_rf)
    return shown


template(ev.evt_reserveSwitch_user_moved, variants=["rf"])(_user_moved(True))
template(ev.evt_reserveSwitch_user_moved, variants=["plain"])(_user_moved(False))


@template(ev.evt_reserveSwitch_user_returned)
def _user_returned(s: Shown) -> str:
    # год у даты — только не текущий; «текущий» — год возврата: показ идёт вслед за ним,
    # а слова не зависят от того, когда их нарисовали
    return move.client_returned(text(s, "until"), tz=s.tz,
                                now=lambda: moment.parse_iso(text(s, "returned_at"), s.tz))


# ── возврат без резерва: итог и отдельная просьба сменить запись ─────────────

def _forced_home(journal: bool) -> TemplateFn:
    def shown(s: Shown) -> str:
        return move.forced_home(text(s, "peer"), journal, s.get("record_here") is not False)
    return shown


template(ev.evt_reserveSwitch_forced_home, variants=["journal"])(_forced_home(True))
template(ev.evt_reserveSwitch_forced_home, variants=["replica"])(_forced_home(False))


@template(ev.evt_reserveSwitch_dns_record_manual_needed, variants=["forced"])
def _record_manual_forced(s: Shown) -> str:
    return move.record_manual_forced(text(s, "record"), text(s, "own"), text(s, "current"))
