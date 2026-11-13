"""Счётчик ждущих событий шлюза без своего канала в снимке (`attn`): сборка шлюза, обе формы канала,
приём на сервере (`common/gwchan/gwsnapshot.sanitize`), перенос прежней отметки первой панели на
установке 4.2.0.

Цена ошибки: поле в снимке прежней формы — сведение о шлюзе мимо закрытого списка, который знает
сервер прежнего выпуска; поле при своём канале — сервер говорит «на шлюзе непрочитанное» о шлюзе,
который пишет администратору сам; мусор в поле — число в карточке слота, которого шлюз не
присылал; перенос, который теряет отметку, — шлюз с ботом после обновления молчит, пока
администратор снова не нажмёт /start.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.common import config
from awgbot.common.gwchan import gwsnapshot, id1
from awgbot.domain.gateway import GatewayServices
from awgbot.agent.gw import attn as gw_attn
from awgbot.proto import events as ev
from tests import eventkit
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit import test_gwsnapshot as _snap

pytestmark = pytest.mark.integration

conf_dir, svc = _apply.conf_dir, _apply.svc
pi = _snap.pi

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "db420" / "gateway_host"
TOKEN = "123456789:AA-dummy-token-for-tests"
ADMIN = 7001
SERVER_CAPS = list(id1.server_caps(id1.gateway_caps()))


@pytest.fixture()
def gw(svc, pi, monkeypatch):
    """Шлюз новой формы с ботом; администратор — участник с аккаунтом, в боте не активирован."""
    _snap._no_network(monkeypatch)
    monkeypatch.setattr(config, "BOT_TOKEN", TOKEN)
    svc._guard_info = pi.info()
    svc.bot_username, svc.bot_name = "DUMMY_gw_bot", "DUMMY"
    svc.db.admin_sync(ADMIN)
    svc.set_link_role(True, caps=SERVER_CAPS)
    return svc


def _waiting(svc, n: int) -> None:
    for _ in range(n):
        svc.agent.events.emit(ev.evt_backup_refused, "", {"reason": "DUMMY"})


def test_a_new_form_snapshot_without_an_own_channel_carries_the_count(gw):
    _waiting(gw, 2)
    snap = gw.gw_snapshot()
    assert snap["attn"] == 2 and set(snap) <= set(gwsnapshot.FIELDS_ID1)
    assert gwsnapshot.sanitize(snap)["attn"] == 2
    eventkit.ack(gw, eventkit.queued(gw)[0], channel="cli")
    later = gw.gw_snapshot()
    assert gwsnapshot.delta(snap, later) == {"attn": 1}, "число сменилось — дельта только им"


def test_after_the_activation_the_field_is_gone_and_the_delta_says_so(gw):
    _waiting(gw, 1)
    before = gw.gw_snapshot()
    assert gw.agent.attn.mark(ADMIN)
    after = gw.gw_snapshot()
    assert "attn" not in after and gwsnapshot.delta(before, after) == {"attn": None}
    seen = gwsnapshot.apply_delta(gwsnapshot.sanitize(before), gwsnapshot.sanitize({"attn": None}))
    assert "attn" not in seen, "сервер не снял поле по дельте"


def test_an_own_channel_with_the_bot_off_the_line_carries_no_field(gw):
    """Бот не ответил на старте (имени нет) — канал всё равно свой: работает письмо по эскалации."""
    gw.agent.attn.mark(ADMIN)
    gw.bot_username = gw.bot_name = ""
    _waiting(gw, 1)
    assert "attn" not in gw.gw_snapshot()


def test_a_gateway_without_a_bot_carries_the_count_whatever_was_marked(gw, monkeypatch):
    gw.agent.attn.mark(ADMIN)
    monkeypatch.setattr(config, "BOT_TOKEN", "")
    _waiting(gw, 1)
    snap = gw.gw_snapshot()
    assert snap["adapters"] == [] and snap["attn"] == 1


def test_a_prior_form_snapshot_never_carries_the_field(svc, pi, monkeypatch):
    """Сторож прежней формы: шлюз без своего канала с ждущими событиями — поля всё равно нет, состав —
    ровно прежний закрытый список."""
    _snap._no_network(monkeypatch)
    monkeypatch.setattr(config, "BOT_TOKEN", "")
    svc._guard_info = pi.info()
    svc.db.admin_sync(ADMIN)
    _waiting(svc, 3)
    snap = svc.gw_snapshot()
    assert "attn" not in snap and "attn" not in gwsnapshot.FIELDS and set(snap) <= set(gwsnapshot.FIELDS)


@pytest.mark.parametrize("value, kept", [(0, 0), (3, 3), (999, 999), (None, None)])
def test_the_server_takes_a_whole_count_in_range_and_its_disappearance(value, kept):
    assert gwsnapshot.sanitize({"attn": value}) == {"attn": kept}


@pytest.mark.parametrize("value", [-1, 1000, True, "3", 2.0, [1], {"n": 1}])
def test_the_server_drops_anything_else(value):
    assert "attn" not in gwsnapshot.sanitize({"attn": value})


# ── перенос прежней отметки на установке 4.2.0 ───────────────────────────────

def test_the_first_panel_mark_of_a_4_2_0_gateway_becomes_the_activation_of_its_bot(tmp_path, monkeypatch, conf_dir):
    from tests.integration.test_migrate_420 import _migrated, _restore
    env = dict(line.split("=", 1) for line in (FIX / "env").read_text(encoding="utf-8").split())
    monkeypatch.setattr(config, "BOT_TOKEN", env["BOT_TOKEN"])
    monkeypatch.setattr(config, "ADMIN_ID", int(env["ADMIN_ID"]))
    db, _report = _migrated(_restore("gateway_host", tmp_path / "bot.db"))
    try:
        svc = GatewayServices(db)
        svc.db.admin_sync(int(env["ADMIN_ID"]))
        assert db.get_state(gw_attn.FIRST_PANEL_KEY) == "1", "в установке 4.2.0 отметки первой панели нет"
        assert not svc.agent.attn.own_channel()
        assert svc.agent.attn.adopt()
        assert svc.agent.attn.own_channel() and not db.get_state(gw_attn.FIRST_PANEL_KEY)
        assert svc.agent.attn.field() is None
    finally:
        db.close()
