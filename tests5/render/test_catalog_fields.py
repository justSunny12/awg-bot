"""Шаблоны событий по полям нынешнего каталога: каждый читает то, что событие везёт.

Цена ошибки: шаблон читает поле прежней схемы — тревога о смене доступа администратора называет аккаунт
`0`, расхождение конфигурации шлюза приходит с пустым перечнем, отказ восстановления — кодом вместо слов,
смена порта sshd на шлюзе идёт запасной строкой, а не словами.
"""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import get_args

import pytest

from awgbot.agent.backups.model import RestoreCode
from awgbot.agent.routing.model import NoBackupCode
from awgbot.agent.sshaccess.model import OwnerKind
from awgbot.proto import events as ev
from awgbot.proto.events_load import catalog
from awgbot.render import events, firewall, regional, restore, service
from awgbot.render import routing as access
from awgbot.render.events import ref
from awgbot.render.gateway import drift
from awgbot.render.words import OS_SHOWN

TZ = timezone(timedelta(hours=3))
SLOT = {"id": 3, "name": "Дача"}


def _shown(kind: str, variant: str, fields: dict, role: str = "admin") -> str:
    tmpl = events.find(kind, variant, role)
    assert tmpl is not None, (kind, variant, role)
    return tmpl.marked(fields, TZ)


def _reads_only_catalog(kind: str, variant: str, fields: dict) -> None:
    """Образец теста — поля записи каталога (общие и варианта), а не выдуманные."""
    known = set(catalog()[kind].resolved(variant).fields)
    assert set(fields) <= known, sorted(set(fields) - known)


# ── порт sshd шлюза ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("variant, ok", [("followed", True), ("reassert_failed", False)])
@pytest.mark.parametrize("owner", [*get_args(OwnerKind), None])
def test_the_gateway_ssh_port_reads_its_own_event(variant, ok, owner):
    fields = {"before": 22, "after": 2222} | ({"owner": owner} if owner is not None else {})
    _reads_only_catalog(ev.evt_gateway_ssh_port_followed, variant, fields)
    got = _shown(ev.evt_gateway_ssh_port_followed, variant, fields)
    assert got == firewall.gateway_port_followed(22, 2222, firewall.gateway_who(owner), ok)


def test_every_sshd_owner_has_words_and_an_unnamed_owner_names_nobody():
    assert set(firewall.GW_WHO) == set(get_args(OwnerKind))
    assert len(set(firewall.GW_WHO.values())) == len(firewall.GW_WHO)
    assert firewall.gateway_who(None) == "" and firewall.gateway_who("unknown") == ""
    # правка без владельца конфига — та же фраза, что у прежней правки мимо бота, а не «другой процесс»
    assert "sshd_config" in firewall.GW_WHO["none"] and firewall.GW_WHO["none"] != firewall.GW_WHO["generator"]


# ── отказ восстановления ─────────────────────────────────────────────────────

@pytest.mark.parametrize("code", [c for c in get_args(RestoreCode) if c])
def test_every_restore_refusal_code_reads_as_words(code):
    fields = {"reason": code}
    _reads_only_catalog(ev.evt_backup_restore_failed, "", fields)
    assert code in restore.RESTORE_WHY
    assert _shown(ev.evt_backup_restore_failed, "", fields) == restore.failed_text(restore.RESTORE_WHY[code])


def test_restore_refusal_words_are_distinct_and_unknown_code_is_unnamed():
    assert set(restore.RESTORE_WHY) == {c for c in get_args(RestoreCode) if c}
    assert len(set(restore.RESTORE_WHY.values())) == len(restore.RESTORE_WHY)
    got = _shown(ev.evt_backup_restore_failed, "", {"reason": ""})
    assert got == restore.failed_text(restore.WHY_UNNAMED)


def test_the_system_text_of_a_restore_refusal_is_a_separate_cut_monospace_line():
    detail = "x" * (OS_SHOWN + 50) + "<"
    got = _shown(ev.evt_backup_restore_failed, "", {"reason": "swap", "os": detail})
    head, line = got.split("\n")
    assert head == restore.failed_text(restore.RESTORE_WHY["swap"])
    assert line.startswith("<code>") and line.endswith("…</code>") and len(line) == len("<code></code>") + OS_SHOWN


def test_the_restore_report_has_no_version_line():
    fields = {"at": "2026-11-27T12:00:00+03:00", "gateways": [SLOT], "labels": ["дача"], "cases": ["restored"],
              "lost_devices": [], "lost_profiles": [], "lost_addresses": []}
    _reads_only_catalog(ev.evt_backup_restore_done, "", fields)
    got = _shown(ev.evt_backup_restore_done, "", fields)
    assert got == restore.done_text(fields["at"], restore._slots(events.Shown("", "", "", fields, TZ)), [], 0,
                                    tz=TZ, ref_at=restore.now(TZ))


# ── смена доступа администратора ─────────────────────────────────────────────

@pytest.mark.parametrize("variant, words", [("added", service.added), ("replaced", service.replaced)])
@pytest.mark.parametrize("account, who", [
    ({"provider": "telegram", "subject": "100200300", "name": "Проба", "handle": "proba"},
     service.account(0, "Проба", "proba")),
    ({"provider": "telegram", "subject": "100200300", "name": "Проба"}, service.account(0, "Проба")),
    ({"provider": "telegram", "subject": "100200300", "name": ""}, service.account(100200300)),
])
def test_the_admin_account_is_named_from_the_binding(variant, words, account, who):
    fields = {"account": account}
    _reads_only_catalog(ev.evt_service_admin_access_changed, variant, fields)
    assert _shown(ev.evt_service_admin_access_changed, variant, fields) == words(who)
    assert "<code>0</code>" not in who


# ── расхождение конфигурации шлюза ───────────────────────────────────────────

def test_the_drift_reads_its_items():
    items = [{"kind": "env", "key": "admin_ips", "mine": "192.0.2.10 192.0.2.11", "theirs": "192.0.2.12"},
             {"kind": "admin_missing", "mine": "192.0.2.10", "theirs": ""},
             {"kind": "admin_missing", "mine": "192.0.2.11", "theirs": ""},
             {"kind": "admin_gone", "mine": "", "theirs": "192.0.2.12"},
             {"kind": "env", "key": "lan_mode", "mine": "1", "theirs": "0"},
             {"kind": "env", "key": "lan_subnets", "mine": "192.0.2.0/24", "theirs": ""},
             {"kind": "contract", "mine": "", "theirs": ""}]
    fields = {"slot": SLOT, "items": items, "cut": True}
    _reads_only_catalog(ev.evt_gateway_config_drift, "", fields)
    rows = [("ADMIN_IPS", "устройства администратора", items[0]["mine"], items[0]["theirs"]),
            ("LAN_MODE", "VPN-транзит", "1", "0"), ("LAN_SUBNETS", "локальные подсети", "192.0.2.0/24", ""),
            drift.LINK_ROW]

    def more(n: int) -> str:
        return ref("drift", 3, f"и ещё {n}")
    admin = (drift.admin_group(["192.0.2.10", "192.0.2.11"], {}, drift.ADMIN_MISSING, drift.DRIFT_MAX_LINES, more)
             + drift.admin_group(["192.0.2.12"], {}, drift.ADMIN_GONE, drift.DRIFT_MAX_LINES, more))
    want = drift.drift_text(ref("slot", 3, "Дача"), rows, "", admin, ref("drift", 3, "весь список"))
    assert _shown(ev.evt_gateway_config_drift, "", fields) == want
    assert "192.0.2.11" in want and "VPN-транзит" in want.split("\n")[0]


def test_every_drift_key_of_the_agent_has_a_name():
    from awgbot.agent.slots.model import DriftKey
    assert set(drift.ENV_KEYS) == {k for k in get_args(DriftKey) if k}


# ── РФ-доступ ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("code", get_args(NoBackupCode))
def test_the_missing_spare_reason_reads_as_words(code):
    fields = {"slot": SLOT, "backup_why": code, "peer": "Beta"}
    _reads_only_catalog(ev.evt_regionalRouting_unavailable, "no_path", fields)
    got = _shown(ev.evt_regionalRouting_unavailable, "no_path", fields)
    why = regional.no_backup_why(code, "Beta")
    assert why and got == regional.gw_no_path(ref("slot", 3, "Дача"), peer="Beta", peer_why=why)


def test_a_spare_slot_reads_as_the_gateways_of_the_peer():
    slot = {"id": 9, "name": "шлюзы «Beta»"}
    fields = {"slot": slot, "spare": True, "also": [SLOT]}
    _reads_only_catalog(ev.evt_regionalRouting_unavailable, "gateway_down", fields)
    got = _shown(ev.evt_regionalRouting_unavailable, "gateway_down", fields)
    assert got == regional.gw_down(ref("slot", 9, "шлюзы «Beta»"), virtual_name="шлюзы «Beta»",
                                   also=[ref("slot", 3, "Дача")])
    assert regional.no_backup_why("", "Beta") == ""


@pytest.mark.parametrize("variant, body", [("down", regional.SRC_DOWN), ("gone", regional.SRC_GONE)])
@pytest.mark.parametrize("os", ["connect: timed out", None])
def test_a_failed_list_source_shows_the_system_text_or_nothing(variant, body, os):
    fields = {"url": "https://example.org/list.txt", "tries": 3} | ({"os": os} if os else {})
    _reads_only_catalog(ev.evt_regionalRouting_lists_update_failed, variant, fields)
    err = f"<code>{os}</code>\n\n" if os else ""
    want = body.format(url="https://example.org/list.txt", err=err, tries=3)
    assert _shown(ev.evt_regionalRouting_lists_update_failed, variant, fields) == want
    assert "?" not in want


@pytest.mark.parametrize("kind, words", [(ev.evt_regionalRouting_access_granted, access.granted_holder),
                                         (ev.evt_regionalRouting_access_revoked, access.revoked_holder)])
@pytest.mark.parametrize("owner, shown", [({"id": 12, "name": "Ксения"}, "Ксения"), (None, "Проба")])
def test_the_holder_sees_the_owner_by_the_name_of_the_owner_field(kind, words, owner, shown):
    fields = {"profile": {"id": 12, "name": "Проба"}} | ({"owner": owner} if owner else {})
    _reads_only_catalog(kind, "", fields)
    assert _shown(kind, "", fields, role="holder") == words(ref("profile_tg", 12, shown))
