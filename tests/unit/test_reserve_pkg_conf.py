"""Части настроек пакета переезда (`conf.agent`, `conf.bot`, `app_guest`): сборка из
нынешнего каталога и раскладка гостю обратно одной таблицей (`conftable.MAP`).

Цена ошибки: ключ, который по дороге «настройки → части → настройки» потерялся или
сменил значение, — гость ведёт пользователей основы не её цифрами; часть, разложенная
не по файлам каталогов частей, — следующему выпуску переделывать формат пакета.
"""
from __future__ import annotations

import pytest
import yaml

from awgbot.agent.reserve.package import confparts, conftable
from awgbot.util.rsvpkg import bot as pkgbot

pytestmark = pytest.mark.unit

TOKEN = "12345:DUMMY-token"
_MISS = object()


def _at(obj, key):
    for k in key.split(".") if key else ():
        if not isinstance(obj, dict) or k not in obj:
            return _MISS
        obj = obj[k]
    return obj


def _full_catalog(tmp_path) -> None:
    """Каталог, где есть каждый ключ таблицы — со своим значением."""
    app = {"client_config": {"dns1": "198.51.100.53", "mtu": 1376}, "timezone": "Asia/Yekaterinburg",
           "awg": {"protocol_id": "amnezia-awg2", "interface": "awg0"},
           "network": {"server_host": "vpn.example.org", "server_port": 51820, "subnet_prefix": "10.8.1",
                       "subnet_cidr": "10.8.1.0/24", "ip_host_start": 2, "ip_host_end": 254, "ssh_port": 22},
           "routing": {}, "bonus": {"x": 1}, "scheduler": {"monitor_minutes": 5}}
    for sfile, skey, _p, _f, _k in conftable.MAP:
        if sfile == "app.yaml" and skey.startswith("routing."):
            app["routing"][skey.split(".", 1)[1]] = {"failover": {"enabled": True, "window_samples": 10}}.get(
                skey.split(".", 1)[1], f"DUMMY-{skey}")
    app["routing"]["dnsmasq_conf"] = "/etc/dnsmasq.d/x.conf"
    (tmp_path / "app.yaml").write_text(yaml.safe_dump(app, allow_unicode=True), encoding="utf-8")
    for sfile, skey, _p, _f, _k in conftable.MAP:
        if not skey and sfile.endswith(".yaml"):
            (tmp_path / sfile).write_text(yaml.safe_dump({"value": f"DUMMY-{sfile}", "n": 3}), encoding="utf-8")
    (tmp_path / "reserve.yaml").write_text(yaml.safe_dump({"quorum": {"probe_seconds": 7, "port": 8790},
                                                           "rf_block_minutes": 9, "ready": True}), encoding="utf-8")
    (tmp_path / "updates.yaml").write_text("repo: DUMMY/elsewhere\n", encoding="utf-8")


def test_settings_to_parts_to_settings_keeps_every_key_of_the_table(tmp_path):
    _full_catalog(tmp_path)
    parts = confparts.build(str(tmp_path), TOKEN)
    conf, guest = confparts._sources(str(tmp_path), TOKEN)
    back = {p: confparts.back(parts, p) for p in confparts.PARTS}
    for sfile, skey, part, _tf, _tk in conftable.MAP:
        src = (guest if part == conftable.GUEST else conf)[sfile]
        want, got = _at(src, skey), _at(back[part].get(sfile, _MISS), skey)
        assert want is not _MISS, f"условие теста: в каталоге нет {sfile}:{skey}"
        assert got == want, f"{sfile}:{skey} — {got!r} вместо {want!r}"


def test_the_parts_are_laid_out_by_the_files_of_the_part_catalogs(tmp_path):
    _full_catalog(tmp_path)
    parts = confparts.build(str(tmp_path), TOKEN)
    assert set(parts) == set(confparts.PARTS)
    for part, files in parts.items():
        assert files and set(files) == {e[3] for e in conftable.MAP if e[2] == part}, (part, sorted(files))
    assert parts["conf.bot"]["bot/bot.env"] == {"BOT_TOKEN": TOKEN}
    assert set(parts["conf.bot"]["bot/display.yaml"]) == {"quiet_hours", "notifications", "bot_identity"}
    assert set(parts["conf.agent"]["agent/routing.yaml"]["routing"]) | set(
        parts["conf.agent"]["agent/gateways.yaml"]["routing"]) == {
        e[1].split(".", 1)[1] for e in conftable.MAP if e[1].startswith("routing.")}, "раздел маршрутизации не целиком"
    assert parts["app_guest"]["agent/reserve.yaml"] == pkgbot.guest_reserve(str(tmp_path))


def test_what_is_not_in_the_table_does_not_travel(tmp_path):
    _full_catalog(tmp_path)
    flat = yaml.safe_dump(confparts.build(str(tmp_path), TOKEN), allow_unicode=True)
    for word in ("bonus", "scheduler", "ssh_port", "awg0", "dnsmasq", "elsewhere", "ADMIN_ID", "/etc/"):
        assert word not in flat, word
    assert "ready" not in confparts.build(str(tmp_path), TOKEN)["app_guest"]["agent/reserve.yaml"]


def test_the_reverse_takes_only_table_keys_and_whole_files_only_as_mappings():
    parts = {"conf.agent": {"agent/limits.yaml": "не словарь", "agent/evil.yaml": {"x": 1},
                            "agent/routing.yaml": {"routing": {"enabled": True, "deep": 1}}},
             "conf.bot": "не словарь"}
    assert confparts.back(parts, "conf.agent") == {"app.yaml": {"routing": {"enabled": True}}}
    assert confparts.back(parts, "conf.bot") == {} and confparts.back(parts, "app_guest") == {}


def test_the_guest_whitelists_come_from_the_table():
    """Белые списки приёма — те же, что у таблицы: файлы гостя (без описания бота — его у
    гостя не читает никто), разделы app.yaml, ключи разделов хоста."""
    whole = {e[0][:-5] for e in conftable.MAP if not e[1] and e[0].endswith(".yaml")}
    assert set(pkgbot.CONF_FILES) == whole - {"bot_identity"}
    assert set(pkgbot.APP_SECTIONS) == {"client_config", "timezone", "routing"}
    assert {s: set(k) for s, k in pkgbot.APP_GUEST_KEYS.items()} == {
        s: {e[1].split(".", 1)[1] for e in conftable.MAP if e[2] == conftable.GUEST and e[1].startswith(s + ".")}
        for s in ("awg", "network")}
