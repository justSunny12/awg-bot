"""Образцы модуля users: профиль пользователя с тремя местами и профиль администратора."""
from __future__ import annotations

from awgbot.agent.identity.model import BindingRef
from awgbot.agent.users import model as m
from awgbot.proto.types import Page
from tests.fakeagent import MOMENT, fill
from tests.fakeagent_samples import ADMIN, PROFILE, SERVICE, USER, USER_TG
from tests.fakeagent_samples.identity import ISSUED

OWNED = m.Profile(id=PROFILE, name="Vera", kind="owner", service=False, admin=False, state="active", participant=USER,
                  device_limit=3, blocked=[], routing=False, created_at=MOMENT)
ADMIN_PROFILE = fill(m.Profile, id=1, name="Admin", admin=True, state="active", participant=ADMIN, device_limit=5,
                     created_at=MOMENT)

SAMPLES = {
    "admin": ADMIN_PROFILE,
    "admin_ensure": ADMIN_PROFILE,
    "claimed": None,
    "create": m.Created(profile=OWNED, invite=ISSUED),
    "get": OWNED,
    "holder_ensure": fill(m.Profile, id=8, name="Holder", kind="guest", state="active", participant=USER,
                          created_at=MOMENT),
    "invite": ISSUED,
    "limit_put": OWNED,
    "name_put": OWNED,
    "list": Page(items=(ADMIN_PROFILE, OWNED)),
    "mask_put": [],
    "recipients": [m.Recipient(participant=USER, owns=[PROFILE], holds=False, bindings=[
        BindingRef(provider="telegram", subject=str(USER_TG), label="Vera", handle="")])],
    "of_participant": fill(m.Owned, own=PROFILE, name="Vera"),
    "remove": fill(m.Removed, done=True),
    "service": SERVICE,
}
