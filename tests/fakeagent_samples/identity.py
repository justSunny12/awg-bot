"""Образцы модуля identity: администратор с привязкой Telegram, коды и ключи API."""
from __future__ import annotations

from awgbot.agent.identity import model as m
from tests.fakeagent import MOMENT, fill
from tests.fakeagent_samples import ADMIN, ADMIN_TG, CODE, USER

BINDING = m.Binding(provider="telegram", subject=str(ADMIN_TG), label="Admin", handle="", seen_at=MOMENT,
                    created_at=MOMENT)
ADMIN_PARTICIPANT = m.Participant(id=ADMIN, name="Admin", roles=["admin"], bindings=[BINDING])
ISSUED = m.Issued(code=CODE, expires_at=MOMENT)

SAMPLES = {
    "admin": ADMIN_PARTICIPANT,
    "admin_code": ISSUED,
    "admin_put": ADMIN_PARTICIPANT,
    "apikey_issue": fill(m.KeyIssued, id="dummyk01", key="awg_dummyk01_DUMMYSECRET"),
    "apikey_list": [fill(m.Key, id="dummyk01", participant=ADMIN, created_at=MOMENT)],
    "apikey_revoke": True,
    "apikey_verify": m.KeyOwner(actor="apikey:dummyk01", participant=ADMIN),
    "claim": fill(m.Claimed, participant=USER, fresh=True),
    "code_drop": True,
    "code_issue": ISSUED,
    "code_live": True,
    "code_retarget": True,
    "get": ADMIN_PARTICIPANT,
    "label_put": True,
    "of_binding": ADMIN_PARTICIPANT,
    "participant_drop": True,
    "peer_admin": None,
    "peer_admin_put": None,
}
