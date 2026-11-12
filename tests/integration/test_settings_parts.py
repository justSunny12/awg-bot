"""Модуль настроек и фасад конфигурации в раскладке по каталогам частей: ключи в коде
прежние, файл находит таблица раскладки; без каталога агента — прежняя раскладка.

Цена ошибки: чтение по частям, давшее не то, что прежний каталог, — служба работает на
других цифрах после переноса; запись не в тот файл — правка из чата теряется при первой
перечитке; diff и on-change не по прежним ключам — горячее применение молчит; своя
запись, разбудившая вотчдог, — лишний цикл применения на каждую кнопку.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from watchdog.events import FileModifiedEvent, FileMovedEvent

from awgbot.common import conflayout, settings
from awgbot.runtime import conf_watcher
from tests.conftest import restore_settings

ROOT = Path(__file__).resolve().parents[2]
CONF = ROOT / "conf"
_MISS = object()


def _leaves(d, prefix):
    if isinstance(d, dict) and d:
        for k, v in d.items():
            yield from _leaves(v, f"{prefix}.{k}")
    else:
        yield prefix


def _walk(obj, path):
    for seg in path.split("."):
        if not isinstance(obj, dict) or seg not in obj:
            return _MISS
        obj = obj[seg]
    return obj


def _make_parts(base: Path) -> Path:
    """Каталоги частей из шаблонов поставки; прежнего conf/ рядом нет. Каталог conf — как его
    передаёт служба."""
    for part in conflayout.PARTS:
        shutil.copytree(CONF / part, base / part)
    return base / "conf"


def _make_legacy(base: Path) -> Path:
    d = base / "conf"
    d.mkdir(parents=True)
    for f in CONF.glob("*.yaml"):
        shutil.copy2(f, d / f.name)
    return d


@pytest.fixture
def parts(tmp_path):
    conf = _make_parts(tmp_path)
    settings.init(conf)
    yield tmp_path
    restore_settings()


def _all_keys() -> list[str]:
    out: list[str] = []
    for stem in conflayout.stems():
        data = yaml.safe_load((CONF / f"{stem}.yaml").read_text(encoding="utf-8")) or {}
        out += list(_leaves(data, stem))
    return out


def test_reads_give_the_same_values_as_the_prior_layout(tmp_path):
    keys = _all_keys()
    sections = ["app.routing", "app.network", "app.gateway", "reserve.quorum", "notifications.client_events"]
    try:
        settings.init(_make_legacy(tmp_path / "legacy"))
        before = {k: settings.get(k, _MISS) for k in keys + sections}
        settings.init(_make_parts(tmp_path / "parts"))
        after = {k: settings.get(k, _MISS) for k in keys + sections}
    finally:
        restore_settings()
    assert len(keys) > 150
    assert after == before


def _one_key_per_file() -> dict[str, str]:
    """По ключу настроек на каждый файл частей — из прежних шаблонов, первым по порядку."""
    out: dict[str, str] = {}
    for key in _all_keys():
        out.setdefault(conflayout.locate(key)[0], key)
    assert set(out) == set(conflayout.files()), "условие теста: ключ на каждый файл"
    return out


def _bytes(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_write_then_read_in_every_file_of_the_parts(parts):
    root = parts
    for name, key in _one_key_per_file().items():
        before = _bytes(root)
        value = f"DUMMY-{key}"
        changed = settings.set_value(key, value)
        assert changed == [key], (key, changed)
        assert settings.get(key) == value
        on_disk = yaml.safe_load((root / name).read_text(encoding="utf-8"))
        assert _walk(on_disk, conflayout.locate(key)[1]) == value, (name, key)
        after = _bytes(root)
        assert {f for f in after if after[f] != before.get(f)} == {name}, f"{key}: запись не только в {name}"
        assert (root / name).read_text(encoding="utf-8").startswith("# "), f"{name}: шапка шаблона потеряна"
    assert not (root / "conf").exists(), "запись создала прежний каталог"
    settings.init(root / "conf")
    for _name, key in _one_key_per_file().items():
        assert settings.get(key) == f"DUMMY-{key}", key


def test_changes_and_hooks_are_named_by_the_prior_keys(parts):
    seen = []
    settings.on_change("app.routing", lambda k, v: seen.append((k, v)))
    assert settings.set_value("app.routing.enabled", True) == ["app.routing.enabled"]
    assert settings.set_value("app.routing.failover.window_samples", 12) == ["app.routing.failover.window_samples"]
    assert seen == [("app.routing.enabled", True), ("app.routing.failover.window_samples", 12)]
    assert settings.set_value("app.routing.enabled", True) == [] and len(seen) == 2


def test_reload_takes_a_hand_edit_and_a_broken_file_keeps_the_values(parts):
    gw = parts / "agent" / "gateways.yaml"
    gw.write_text(gw.read_text(encoding="utf-8").replace("probe_seconds: 30", "probe_seconds: 45"), encoding="utf-8")
    assert settings.reload() == ["app.routing.probe_seconds"]
    assert settings.get_int("app.routing.probe_seconds") == 45
    gw.write_text("routing: [unclosed\n", encoding="utf-8")
    assert settings.reload() == []
    assert settings.get_int("app.routing.probe_seconds") == 45 and settings.get("app.routing.failover.enabled") is True


def test_drop_keys_by_the_table_and_skips_keys_without_a_row(parts):
    assert settings.get("app.scheduler.backup_day") == 1
    assert settings.drop_keys(["app.scheduler.backup_day", "app.no_such.key"]) == ["app.scheduler.backup_day"]
    assert settings.get("app.scheduler.backup_day") is None
    data = yaml.safe_load((parts / "agent" / "schedule.yaml").read_text(encoding="utf-8"))
    assert "backup_day" not in data["scheduler"] and data["scheduler"]["backup_hour"] == 12


def test_a_key_without_a_row_or_wider_than_a_row_is_not_written(parts):
    before = _bytes(parts)
    for key in ("app.no_such.key", "app.routing"):
        with pytest.raises(KeyError):
            settings.set_value(key, 1)
    assert _bytes(parts) == before


def test_a_broken_part_file_refuses_the_write_and_names_its_file(parts):
    net = parts / "agent" / "network.yaml"
    net.write_text(net.read_text(encoding="utf-8") + "network:\n  ssh_port: 23\n", encoding="utf-8")
    with pytest.raises(settings.SettingsWriteError) as e:
        settings.set_value("app.network.ssh_port", 2222)
    assert "agent/network.yaml" in str(e.value) and "conf/" not in str(e.value)
    assert settings.get_int("app.network.ssh_port") == 22


def test_a_missing_part_catalog_is_not_created(parts):
    shutil.rmtree(parts / "bot")
    settings.init(parts / "conf")
    assert settings.get("quiet_hours.quiet_hours_start") is None
    with pytest.raises(FileNotFoundError):
        settings.set_value("quiet_hours.quiet_hours_start", 21)
    assert not (parts / "bot").exists(), "каталог части создан не установщиком"


def test_a_missing_part_file_is_created_under_the_key(parts):
    (parts / "agent" / "limits.yaml").unlink()
    settings.init(parts / "conf")
    assert settings.set_value("limits.traffic_bonus_gb", 7) == ["limits.traffic_bonus_gb"]
    assert yaml.safe_load((parts / "agent" / "limits.yaml").read_text(encoding="utf-8")) == {"traffic_bonus_gb": 7}


def test_own_write_does_not_wake_the_watcher_and_a_hand_edit_does(parts, monkeypatch):
    handler = conf_watcher._Handler()
    real = os.replace
    flags = []

    def replace(src, dst):
        real(src, dst)
        flags.append(settings.is_self_writing())
        handler.on_moved(FileMovedEvent(str(src), str(dst)))
        handler.on_modified(FileModifiedEvent(str(dst)))

    monkeypatch.setattr(settings.os, "replace", replace)
    settings.set_value("app.network.ssh_port", 2222)
    settings.drop_keys(["app.scheduler.backup_day"])
    monkeypatch.setattr(settings.os, "replace", real)
    assert flags == [True, True] and handler._timer is None, "своя запись разбудила вотчдог"
    handler.on_modified(FileModifiedEvent(str(parts / "agent" / "network.yaml")))
    try:
        assert handler._timer is not None, "правка руками не разбудила вотчдог"
    finally:
        handler._timer.cancel()


def test_the_watcher_follows_the_part_catalogs(tmp_path):
    legacy = _make_legacy(tmp_path / "legacy")
    assert conf_watcher.watch_dirs(legacy) == [str(legacy)]
    conf = _make_parts(tmp_path / "parts")
    assert conf_watcher.watch_dirs(conf) == [str(tmp_path / "parts" / "agent"), str(tmp_path / "parts" / "bot")]
    shutil.rmtree(tmp_path / "parts" / "bot")
    assert conf_watcher.watch_dirs(conf) == [str(tmp_path / "parts" / "agent")]


def test_without_the_agent_catalog_the_prior_layout_works_as_before(tmp_path):
    conf = _make_legacy(tmp_path)
    (tmp_path / "bot").mkdir()                               # каталог бота без каталога агента — не раскладка
    try:
        settings.init(conf)
        assert settings.set_value("app.routing.probe_seconds", 31) == ["app.routing.probe_seconds"]
    finally:
        restore_settings()
    assert "probe_seconds: 31" in (conf / "app.yaml").read_text(encoding="utf-8")
    assert not list((tmp_path / "bot").iterdir())


_PROBE = """
import json
from awgbot.common import config as c
names = ("ROLE", "TZ_NAME", "GUEST", "GW_LINK_IF", "GW_CONF_DIR", "GW_UNIT", "PROTOCOL_ID", "AWG_INTERFACE",
         "AWG_DIR", "MIGRATION_INTERFACE", "SUBNET_PREFIX", "IP_HOST_START", "IP_HOST_END", "SSH_PORT",
         "SERVER_HOST", "SERVER_PORT", "ROUTING_GW_INTERFACE", "ROUTING_CLIENT_SUBNET", "ROUTING_TABLE",
         "ROUTING_FWMARK", "ROUTING_LINK_PORTS", "ROUTING_LINK_CIDRS", "ROUTING_GATEWAYS_MAX", "ROUTING_LAN_SPACE",
         "ROUTING_DNSMASQ_CONF", "ROUTING_DNSMASQ_SERVICE", "ROUTING_LISTS_HOME_URLS", "DNS1", "DNS2", "MTU",
         "KEEPALIVE_SECONDS", "CLIENT_ALLOWED_IPS", "SERVER_NAME", "WATCHER_DEBOUNCE_SECONDS",
         "MISFIRE_GRACE_INTERVAL_SECONDS", "MISFIRE_GRACE_EXPIRY_SECONDS", "MISFIRE_GRACE_CRON_SECONDS",
         "MISSING_SWEEPS_THRESHOLD", "HISTORY_RETENTION_YEARS", "HISTORY_PURGE_BATCH_SIZE",
         "HISTORY_ACTION_LOG_DAYS", "UPDATES_REPO", "UPDATES_ASSET_NAME", "PERIOD_CHOICES", "PERIOD_LABELS",
         "NOTIFY_THRESHOLDS_MINUTES", "BOT_NAME", "BOT_DESCRIPTION", "BOT_SHORT_DESCRIPTION")
print(json.dumps({n: getattr(c, n) for n in names}, ensure_ascii=False, default=str))
"""

_EDITS = {"app.role": "gateway", "app.timezone": "Asia/Yekaterinburg", "app.gateway.unit": "awg-link-x.service",
          "app.gateway.link_interface": "awglink9", "app.network.server_host": "vpn.example.org",
          "app.routing.link_ports": [8443, 9443], "app.routing.dnsmasq_conf": "/tmp/DUMMY.conf",
          "updates.repo": "DUMMY/elsewhere", "bot_identity.name": "DUMMY-name"}


def _config_seen(conf: Path, data: Path) -> dict:
    env = {**os.environ, "AWG_BOT_CONF_DIR": str(conf), "AWG_BOT_DATA_DIR": str(data), "AWG_BOT_ENV": os.devnull}
    env.pop("AWG_BOT_GUEST", None)
    r = subprocess.run([sys.executable, "-c", _PROBE], cwd=str(ROOT), env=env, capture_output=True, text=True,
                       timeout=60, check=True)
    return json.loads(r.stdout)


def test_config_reads_role_timezone_and_paths_through_the_table(tmp_path):
    legacy, conf = _make_legacy(tmp_path / "legacy"), _make_parts(tmp_path / "parts")
    try:
        for d in (legacy, conf):
            settings.init(d)
            for key, value in _EDITS.items():
                settings.set_value(key, value)
    finally:
        restore_settings()
    was, now = _config_seen(legacy, tmp_path / "d1"), _config_seen(conf, tmp_path / "d2")
    assert (now["ROLE"], now["TZ_NAME"], now["GW_UNIT"], now["ROUTING_LINK_PORTS"], now["UPDATES_REPO"]) == (
        "gateway", "Asia/Yekaterinburg", "awg-link-x.service", [8443, 9443], "DUMMY/elsewhere"), "правки не дошли"
    assert now == was
