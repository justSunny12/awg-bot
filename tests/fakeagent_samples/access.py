"""Образцы модуля access: «кто я» — администратор со своим профилем."""
from __future__ import annotations

from awgbot.agent.access import model as m
from tests.fakeagent_samples import ADMIN, ADMIN_TG, PROFILE

SAMPLES = {
    "whoami": m.Who(actor=f"telegram:{ADMIN_TG}", participant=ADMIN, roles=["admin"], profile=PROFILE, holder=None,
                    held=[], name="Admin"),
}
