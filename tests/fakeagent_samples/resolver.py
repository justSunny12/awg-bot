"""Образцы модуля resolver: резолвер пользователей поставлен, предложения нет."""
from __future__ import annotations

from awgbot.agent.resolver import model as m
from tests.fakeagent import fill

SAMPLES = {
    "decision_put": None,
    "ensure_dropin": None,
    "for_migration": False,
    "info": fill(m.ResolverInfo, dns1="192.0.2.53", dns2="198.51.100.53", installed=True),
    "offer_due": False,
    "on_cancel": None,
    "on_migration_start": None,
    "on_promote": None,
    "tick": None,
}
