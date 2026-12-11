"""awg-bot.sh: возврат на прежнюю версию трогает в каталоге AWG только конфиги продукта
(prev_own_* в install/lib/prevhost.sh, iface_own_unit в previfaces.sh, prev_data_copy,
prev_data_stage и prev_data_put в rollback.sh).

Продукт ведёт интерфейсы с моделью у службы хоста, линки по шаблону имени и, у шлюза,
линк и аплинк своей обвязки. Снимок пишет их перечень; возврат кладёт, убирает и приводит
к снимку только их (и конфиги продукта, заведённые после снимка), а чужой конфиг рядом —
туннель администратора, другой VPN — оставляет как есть вместе с юнитом и интерфейсом и
называет строкой. Снимок без перечня каталог AWG не трогает вовсе.

Цена ошибки: возврат стирает или откатывает чужой туннель и гасит его интерфейс — у
администратора пропадает доступ, о котором продукт не знал. Скрипт настоящий целиком;
systemctl, ip, awg и awg-quick — подставные с журналом вызовов.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests5.kit.shell import host_path
from tests5.scripts.update.test_rollback_gw_files import UNIT_TEXT, _GwFiles
from tests5.scripts.update.test_rollback_iface_kernel import _Kernel
from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_rollback_host_state import AWG0, AWG0_MORE, KEY, LINK, _Net
from tests5.scripts.update.test_update_boot_iface_starting import GW, NEWLINK, _Gw

pytestmark = pytest.mark.unit

FOREIGN = (f"[Interface]\nPrivateKey = {KEY}\nAddress = 203.0.113.1/24\nListenPort = 41000\n\n"
           f"[Peer]\nPublicKey = {KEY}-F\nAllowedIPs = 203.0.113.2/32\n")
FOREIGN_EDITED = FOREIGN + f"\n[Peer]\nPublicKey = {KEY}-G\nAllowedIPs = 203.0.113.3/32\n"
WG9 = "awg-quick@wg9.service"


def _foreign(host: _Net, text: str = FOREIGN) -> None:
    """Туннель администратора рядом с конфигами продукта: модели нет, юнит включён и работает."""
    host.conf_put("wg9", text)
    host.unit_set(WG9, enabled=True, active=True)
    (host.sd / "links" / "wg9").write_text("", encoding="utf-8")


def _touched(did: list[str], name: str) -> list[str]:
    return [c for c in did if name in c]


def _named(out: str, name: str) -> list[list[str]]:
    """Строки о чужих конфигах, назвавшие имя: имена — через пробел после последнего двоеточия."""
    return [ln.rsplit(": ", 1)[-1].split() for ln in out.splitlines() if "ведёт не" in ln and name in ln]


# ── снимок ───────────────────────────────────────────────────────────────────

def test_the_snapshot_lists_the_configs_of_the_product_only(tmp_path):
    host = _Net(tmp_path)
    _foreign(host)
    host.post_update()
    lines = (host.snap / "meta").read_text(encoding="utf-8").splitlines()
    assert "OWNS=1" in lines
    assert sorted(ln for ln in lines if ln.startswith("OWN=")) == ["OWN=awg0", "OWN=awglink"], lines


# ── чужой конфиг ─────────────────────────────────────────────────────────────

def test_a_foreign_config_that_appeared_after_the_snapshot_is_left_with_its_unit_and_named(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awg0", AWG0_MORE)
    _foreign(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "wg9.conf").read_text(encoding="utf-8") == FOREIGN
    assert _touched(host.did(), "wg9") == [] and host.unit_state(WG9) == (True, True)
    assert (host.sd / "links" / "wg9").exists()
    assert _named(r.stdout, "wg9") == [["wg9"]], r.stdout
    # конфиг продукта рядом — как прежде: вернулся, пиры — syncconf
    assert (host.awg / "awg0.conf").read_text(encoding="utf-8") == AWG0 and "awg syncconf awg0" in host.did()


def test_a_foreign_config_edited_after_the_snapshot_stays_as_it_is_now_and_its_unit_is_not_restarted(tmp_path):
    host = _Net(tmp_path)
    _foreign(host)
    host.updated()
    host.live()
    host.conf_put("wg9", FOREIGN_EDITED)
    host.unit_set(WG9, enabled=False, active=False)
    (host.sd / "links" / "wg9").unlink()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "wg9.conf").read_text(encoding="utf-8") == FOREIGN_EDITED
    # по снимку его юнит работал — возврат его всё равно не включает и не запускает
    assert _touched(host.did(), "wg9") == [] and host.unit_state(WG9) == (False, False), host.did()
    assert _named(r.stdout, "wg9") == [["wg9"]], r.stdout


def test_a_foreign_config_that_ran_and_was_edited_is_not_synced_or_restarted(tmp_path):
    host = _Net(tmp_path)
    _foreign(host)
    host.updated()
    host.live()
    host.conf_put("wg9", FOREIGN_EDITED)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "wg9.conf").read_text(encoding="utf-8") == FOREIGN_EDITED
    assert _touched(host.did(), "wg9") == [], host.did()


# ── конфиги продукта — как прежде ────────────────────────────────────────────

def test_a_product_config_added_after_the_snapshot_goes_and_a_foreign_one_beside_it_stays(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awg2", AWG0.replace("192.0.2", "198.51.100"))
    host.model_put("awg2")
    host.unit_set("awg-quick@awg2.service", enabled=True, active=True)
    _foreign(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (host.awg / "awg2.conf").exists() and (host.awg / "wg9.conf").read_text(encoding="utf-8") == FOREIGN
    did = host.did()
    assert "systemctl disable --now awg-quick@awg2.service" in did and _touched(did, "wg9") == [], did
    assert _named(r.stdout, "wg9") == [["wg9"]], r.stdout


def test_a_changed_product_config_comes_back_with_the_restart_of_its_unit(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awglink", NEWLINK)
    _foreign(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK
    assert "systemctl restart awg-link@awglink.service" in host.did(), host.did()


def test_no_foreign_config_no_line(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _named(r.stdout, "awg0") == [], r.stdout


# ── снимок без перечня ───────────────────────────────────────────────────────

def test_a_snapshot_without_the_list_leaves_the_awg_dir_alone_and_returns_the_rest(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awg0", AWG0_MORE)
    host.conf_put("awg2", AWG0.replace("192.0.2", "198.51.100"))
    host.model_put("awg2")
    host.unit_set("awg-quick@awg2.service", enabled=True, active=True)
    _foreign(host)
    meta = host.snap / "meta"
    meta.write_text("".join(ln + "\n" for ln in meta.read_text(encoding="utf-8").splitlines()
                            if not ln.startswith(("OWNS=", "OWN="))), encoding="utf-8")
    was = host.state()
    r = host.rollback()
    now = host.state()
    assert now["awg"] == was["awg"] and now["awg_modes"] == was["awg_modes"], r.stdout + r.stderr
    assert now["db"] == host.before["db"], "база не вернулась"
    assert not [c for c in host.did() if "awg-quick@" in c or "awg-link@" in c or c.startswith(("awg ", "awg-quick "))], \
        host.did()
    # своя строка о снимке без перечня, и возврат — неполный: снимок остаётся
    assert "не помнит" in r.stderr and "легли не полностью" in r.stderr, r.stderr
    assert host.snap.exists()


# ── шлюз ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("named_by", ["status", "unit"])
def test_a_gateway_returns_its_uplink_and_link_and_leaves_a_foreign_config(tmp_path, named_by):
    host = _Gw(tmp_path)
    (host.rootdir / "iface" / "awg0.json").unlink()        # у шлюза моделей интерфейсов нет
    gw_etc = Path(host_path(tmp_path, "GW_ETC_DIR"))
    if named_by == "status":
        gw_etc.mkdir(parents=True, exist_ok=True)
        (gw_etc / "gateway.status").write_text("GW_STATUS=confirmed\nUPLINK_IF=awg0\n", encoding="utf-8")
    else:
        unit = host.unit.parent / "awg-link-gw.service"
        unit.write_text("[Unit]\nAfter=network-online.target awg-quick@awg0.service\n"
                        + unit.read_text(encoding="utf-8"), encoding="utf-8")
    host.updated()
    lines = (host.snap / "meta").read_text(encoding="utf-8").splitlines()
    assert sorted(ln for ln in lines if ln.startswith("OWN=")) == ["OWN=awg0", "OWN=awglink"], lines
    host.live()
    host.conf_put("awg0", AWG0_MORE)
    host.rekeyed()
    _foreign(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "awg0.conf").read_text(encoding="utf-8") == AWG0
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK
    assert (host.awg / "wg9.conf").read_text(encoding="utf-8") == FOREIGN
    assert _touched(host.did(), "wg9") == [] and host.unit_state(WG9) == (True, True), host.did()
    assert _named(r.stdout, "wg9") == [["wg9"]], r.stdout


# ── шлюз, подключённый после снимка ──────────────────────────────────────────

_CUT_GW = ('eval "$(declare -f iface_gw_unsnapped_drop | sed \'1s/^iface_gw_unsnapped_drop/_cut_gw_drop/\')"\n'
           'iface_gw_unsnapped_drop() { _cut_gw_drop; kill -9 $$; }\n')


def _uplink_after_connect(tmp_path: Path):
    """На момент снимка шлюз не подключён: конфиг аплинка лежит, а признаков продукта у него нет (ни модели, ни
    юнита обвязки, ни итога прогона). После снимка шлюз подключили, обвязка назвала аплинк, продукт его правил."""
    host = _GwFiles(tmp_path)
    (host.rootdir / "iface" / "awg0.json").unlink()        # у шлюза моделей интерфейсов нет
    host.unit_file.unlink()
    shutil.rmtree(host.gwetc)
    (host.awg / "awglink.conf").unlink()
    (host.sd / "links" / "awglink").unlink()
    host.unit_set(GW, enabled=False, active=False)
    host.post_update()                                     # шлюз после снимка: возврат — только под сторожем
    assert "OWN=awg0" not in (host.snap / "meta").read_text(encoding="utf-8").splitlines()
    host.unit_file.write_text("[Unit]\nAfter=network-online.target awg-quick@awg0.service\n" + UNIT_TEXT,
                              encoding="utf-8")
    host.etc_put()
    host.conf_put("awglink", NEWLINK)
    (host.sd / "links" / "awglink").write_text("", encoding="utf-8")
    host.unit_set(GW, enabled=True, active=True)
    host.conf_put("awg0", AWG0_MORE)
    return host


def test_the_uplink_of_a_gateway_connected_after_the_snapshot_comes_back(tmp_path):
    host = _uplink_after_connect(tmp_path)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not host.unit_file.exists(), "обвязка, подключённая после снимка, не снята"
    assert (host.awg / "awg0.conf").read_text(encoding="utf-8") == AWG0 and "awg syncconf awg0" in host.did()
    assert _named(r.stdout, "awg0") == [], r.stdout


def test_the_uplink_comes_back_after_a_cut_right_after_the_plumbing_is_removed(tmp_path):
    host = _uplink_after_connect(tmp_path)
    hook = host.tmp / "hook.sh"
    was = hook.read_text(encoding="utf-8")
    hook.write_text(was + _CUT_GW, encoding="utf-8")
    r = host.rollback()
    assert r.returncode == -9, r.stdout + r.stderr
    assert not host.unit_file.exists() and (host.awg / "awg0.conf").read_text(encoding="utf-8") == AWG0_MORE
    hook.write_text(was, encoding="utf-8")
    host.calls.write_text("", encoding="utf-8")
    r = host.settle()
    assert r.returncode == 0 and not (host.rootdir / "prev-return").exists(), r.stdout + r.stderr
    assert (host.awg / "awg0.conf").read_text(encoding="utf-8") == AWG0 and "awg syncconf awg0" in host.did()
    assert _named(r.stdout, "awg0") == [], r.stdout


# ── модели интерфейсов сервера ───────────────────────────────────────────────

def test_the_models_of_the_product_interfaces_go_with_the_returned_configs(tmp_path):
    """Пир, заведённый после снимка, лежит и в модели: останься она — прежняя служба хоста вернула бы его в файл."""
    host = _Net(tmp_path).updated()
    host.live()
    models = host.rootdir / "iface"
    host.conf_put("awg0", AWG0_MORE)
    (models / "awg0.json").write_text(f'{{"peers": ["{KEY}-B"]}}', encoding="utf-8")
    host.conf_put("awg2", AWG0.replace("192.0.2", "198.51.100"))
    host.model_put("awg2")
    (models / "wg9.json.keep").write_text("DUMMY", encoding="utf-8")
    _foreign(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "awg0.conf").read_text(encoding="utf-8") == AWG0
    assert not (models / "awg0.json").exists() and not (models / "awg2.json").exists()
    assert (models / "wg9.json.keep").exists()


def test_a_failed_copy_leaves_the_models_alone(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    host.conf_put("awg0", AWG0_MORE)
    _exe(host.bin / "cp", '#!/bin/sh\ncase "$*" in *"/.prev-data/awg/. "*) exit 1 ;; esac\nexec /bin/cp "$@"\n')
    r = host.rollback()
    assert r.returncode == 1, r.stdout + r.stderr
    assert (host.rootdir / "iface" / "awg0.json").exists()


# ── хвосты и ядро ────────────────────────────────────────────────────────────

def test_own_temporary_tails_go_and_a_foreign_one_stays(tmp_path):
    host = _Net(tmp_path).updated()
    host.live()
    _foreign(host)
    for name in (".strip.AbC123", ".awg0.conf.77.ab12.tmp", ".wg9.conf.77.ab12.tmp"):
        (host.awg / name).write_text("DUMMY", encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (host.awg / ".strip.AbC123").exists() and not (host.awg / ".awg0.conf.77.ab12.tmp").exists()
    assert (host.awg / ".wg9.conf.77.ab12.tmp").exists()


def test_a_foreign_interface_up_outside_any_unit_is_not_taken_down(tmp_path):
    """Администратор после обновления поднял свой туннель руками (без юнита): на момент снимка его в ядре не было."""
    host = _Kernel(tmp_path).updated()
    host.live()
    host.conf_put("wg7", FOREIGN)
    (host.sd / "links" / "wg7").write_text("", encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.up("wg7") and _touched(host.did(), "wg7") == [], host.did()
