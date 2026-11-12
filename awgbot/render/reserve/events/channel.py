"""channel.py — шаблоны событий канала Telegram пары (`channel`): гостевой экземпляр
и его вебхук (администратору резерва и, из гостевого экземпляра,
администратору основы), пульт у основы, возврат Telegram домой, пул адресов
Telegram."""
from __future__ import annotations

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.reserve import move, pult, tg

from . import words
from .fields import number, text


@template(ev.evt_channel_at_primary)
def _at_primary(s: Shown) -> str:
    return pult.pult_at_primary(text(s, "peer"))


@template(ev.evt_channel_foreign_owner)
def _foreign_owner(s: Shown) -> str:
    return tg.webhook_foreign_reserve(text(s, "peer"))


@template(ev.evt_channel_guest_not_answering)
def _guest_not_answering(s: Shown) -> str:
    return move.hosting_without_bot(text(s, "peer"), text(s, "reason"))


@template(ev.evt_channel_guest_webhook_restored)
def _guest_webhook_restored(s: Shown) -> str:
    return words.webhook_restored(text(s, "peer"))


@template(ev.evt_channel_guest_webhook_stalled)
def _guest_webhook_stalled(s: Shown) -> str:
    return words.webhook_stalled(text(s, "peer"), text(s, "since"), text(s, "reason"), tz=s.tz)


@template(ev.evt_channel_handed)
def _handed(s: Shown) -> str:
    return pult.pult_handed(text(s, "peer"))


@template(ev.evt_channel_pool_core_lost)
def _pool_core_lost(s: Shown) -> str:
    return tg.tg_pool_core_lost(text(s, "prefix"))


@template(ev.evt_channel_pool_ok)
def _pool_ok(s: Shown) -> str:
    return tg.tg_pool_ok()


@template(ev.evt_channel_pool_stale)
def _pool_stale(s: Shown) -> str:
    return tg.tg_pool_stale(text(s, "since"), tz=s.tz)


@template(ev.evt_channel_reserve_hold_removed)
def _reserve_hold_removed(s: Shown) -> str:
    return move.webhook_stuck_removed(text(s, "peer"))


@template(ev.evt_channel_take_stuck)
def _take_stuck(s: Shown) -> str:
    return move.take_tg_stuck(text(s, "peer"))


@template(ev.evt_channel_taken)
def _taken(s: Shown) -> str:
    return pult.pult_taken(text(s, "peer"), number(s, "after") // 60)


@template(ev.evt_channel_webhook_restored)
def _webhook_restored(s: Shown) -> str:
    return tg.webhook_restored_reserve(text(s, "peer"))


@template(ev.evt_channel_webhook_stalled)
def _webhook_stalled(s: Shown) -> str:
    return tg.webhook_stalled_reserve(text(s, "peer"), text(s, "since"), text(s, "reason"), number(s, "port"),
                                      tz=s.tz)
