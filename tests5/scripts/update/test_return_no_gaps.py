"""awg-bot.sh: возврат на прежнюю версию без пустых окон и без остатков «рядом».

Замена базы, настроек и сторон шлюзов идёт поверх: файлы снимка ложатся на место
переименованием, лишнее уходит после — `bot.db` и `core/core.env` на месте при
каждом переносе. Каталоги «рядом» носят постоянные имена: остаток оборванного
прохода (копии базы, токена бота, ключей) убирают следующая раскладка, ловушка
`rollback` до останова служб и каждое снятие снимка. Срок запуска службы хоста
вмещает возврат данных из её запуска.

Цена ошибки: базы нет посреди возврата — прежний код завёл бы пустую; нет
`core.env` — юнит службы хоста не исполняет и доводку; остаток стадии раздела
хоста лёг бы на место прежнего; копии секретов «рядом» жили бы вечно; возврат,
убитый по сроку запуска, убивался бы на том же месте при каждом запуске. Скрипт
настоящий целиком; подставные `mv` и `cp` — функциями обвязки.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from tests5.kit.shell import ROOT, flat
from tests5.scripts.update.test_core_unit_script import _Units
from tests5.scripts.update.test_rollback_host_files import _Host, _migrated
from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_update_prev_data import _Cross, _files, _next

pytestmark = pytest.mark.unit


def _hook(host: _Cross, body: str) -> None:
    with (host.tmp / "hook.sh").open("a", encoding="utf-8") as f:
        f.write(body + "\n")


def _calls(host: _Cross) -> list[str]:
    return host.calls.read_text(encoding="utf-8").splitlines()


def _left(host: _Cross) -> list[Path]:
    """Каталоги «рядом» возврата, где бы они ни лежали."""
    dirs = {host.data.parent, host.etc.parent}
    for name in ("awg", "root"):
        if hasattr(host, name):
            dirs |= {getattr(host, name), getattr(host, name).parent}
    for d in getattr(host, "d", {}).values():
        dirs |= {d, d.parent}
    return sorted(p for d in dirs if d.exists() for p in d.glob(".*prev-data-*"))


def _plant(path: Path, text: str = "DUMMY stale copy\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _stale(host: _Host) -> dict[str, Path]:
    """Остатки прежнего прохода с чужим файлом — у каждого раздела возврата."""
    adm = host.d["ADMIN_DNS_DIR"]
    return {
        "db": _plant(host.data.parent / f".{host.data.name}.prev-data-in" / "evil.db"),
        "etc": _plant(host.etc.parent / f".{host.etc.name}.prev-data-in" / "evil.yaml"),
        "awg": _plant(host.awg.parent / f".{host.awg.name}.prev-data-in" / "awg9.conf"),
        "gw": _plant(host.root / ".gw-prev-data-in" / "gw-evil.conf"),
        "users-dns": _plant(host.d["USERS_DNS_DIR"].parent / f".{host.d['USERS_DNS_DIR'].name}.prev-data-in" / "evil.conf"),
        "admin-dns": _plant(adm.parent / f".{adm.name}.prev-data-in" / "evil.conf"),
    }


GAP = ('mv() { echo "mv-seen" >> "$CALLS"; '
       'if [[ ! -f "$DATA_DIR/bot.db" || ! -f "$ETC_DIR/core/core.env" || ! -f "$GW_SIDES_DIR/gw-awglink.conf" ]]; '
       'then echo "gap mv $*" >> "$CALLS"; fi; command mv "$@"; }')


# ── 1. пустых окон нет ──────────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["guard", "rollback"])
def test_every_move_of_the_return_sees_the_database_the_core_env_and_the_gateway_side(tmp_path, path):
    host = _Host(tmp_path)
    if path == "guard":
        host.post_update(); host.live()
        _hook(host, GAP)
        host.guard()
        assert host.whose() == "old", _calls(host)
    else:
        host.updated(); host.live()
        _hook(host, GAP)
        r = host.rollback()
        assert r.returncode == 0, r.stdout + r.stderr
    calls = _calls(host)
    assert "mv-seen" in calls, "подставной mv не вызывался — проверка ничего не видела"
    assert not [c for c in calls if c.startswith("gap ")], calls
    assert host.state()["db"] == host.before["db"] and host.state()["root"] == host.before["root"]


# ── 2. настройки: лишнее прочь, режимы и владельцы — снимка ─────────────────

def test_settings_added_after_the_snapshot_go_and_directories_get_the_snapshot_mode_and_owner(tmp_path):
    host = _Cross(tmp_path)
    (host.etc / "agent").chmod(0o750)
    # владелец — каталога снимка, а не процесса: группу нового каталога BSD берёт от родителя
    own = (host.etc / "agent").stat()
    modes = {str(p.relative_to(host.etc)): p.stat().st_mode & 0o777 for p in sorted(host.etc.rglob("*"))}
    files = host.state()["etc"]
    host.sealed()
    (host.etc / "agent").chmod(0o700)
    _plant(host.etc / "agent" / "extra.yaml")
    _plant(host.etc / "fresh" / "deep" / "new.yaml")
    _exe(host.bin / "chown", '#!/bin/sh\necho "chown $*" >> "$CALLS"\nexit 0\n')
    host.calls.write_text("", encoding="utf-8")
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.state()["etc"] == files and not (host.etc / "fresh").exists()
    assert {str(p.relative_to(host.etc)): p.stat().st_mode & 0o777 for p in sorted(host.etc.rglob("*"))} == modes
    assert f"chown {own.st_uid}:{own.st_gid} {host.etc / 'agent'}" in _calls(host), _calls(host)


def test_a_link_to_a_directory_in_place_of_a_settings_file_is_replaced_not_entered(tmp_path):
    host = _Cross(tmp_path).sealed()
    snap = (host.snap / "etc" / "core" / "bot.env").read_bytes()
    outside = tmp_path / "outside"; outside.mkdir()
    env = host.etc / "core" / "bot.env"
    env.unlink(); env.symlink_to(outside)
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert list(outside.iterdir()) == [], "файл снимка ушёл внутрь чужого каталога"
    assert not env.is_symlink() and env.read_bytes() == snap


# ── 3–4. остатки прежнего прохода ───────────────────────────────────────────

def test_leftovers_of_an_earlier_pass_are_dropped_by_the_next_staging_and_never_land(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    _stale(host)
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert _left(host) == [], _left(host)
    adm = host.d["ADMIN_DNS_DIR"]
    for landed in (host.data / "evil.db", host.etc / "evil.yaml", host.awg / "awg9.conf", host.root / "gw-evil.conf",
                   host.d["USERS_DNS_DIR"] / "evil.conf", adm / "evil.conf"):
        assert not landed.exists(), landed
    assert host.host_files() == host.host_before


def test_a_host_section_with_nothing_to_put_drops_a_leftover_stage_instead_of_landing_it(tmp_path):
    host = _Host(tmp_path, admin=False)
    sysd, adm = host.d["SYSCTL_D_DIR"], host.d["ADMIN_DNS_DIR"]
    (sysd / "99-awg-bot.conf").unlink()
    host.updated()
    host.live()
    _plant(sysd / ".awg-bot-prev-data-in.sysctl" / "99-awg-bot.conf", "DUMMY net.ipv4.ip_forward=0\n")
    _plant(adm.parent / f".{adm.name}.prev-data-in" / "dnsmasq.conf")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (sysd / "99-awg-bot.conf").exists(), "остаток стадии лёг на место"
    assert not adm.exists() and _left(host) == [], _left(host)


# ── 5. прерванная раскладка ─────────────────────────────────────────────────

def test_an_interrupt_in_the_middle_of_staging_leaves_nothing_aside_and_the_present_intact(tmp_path):
    host = _Host(tmp_path).updated()
    _migrated(host)
    before, files = host.state(), host.host_files()
    _hook(host, 'cp() { case "$*" in *"/.prev-data/etc/."*) kill -INT $$ ;; esac; command cp "$@"; }')
    r = host.rollback()
    assert r.returncode != 0, r.stdout + r.stderr
    assert _left(host) == [], _left(host)
    assert host.state() == before and host.host_files() == files and host.whose() == "new"
    assert (host.snap / "meta").exists() and (host.snap / "code").is_dir(), "снимок тронут"


# ── 6. снятие снимка убирает и остатки ──────────────────────────────────────

@pytest.mark.parametrize("how", ["forget", "sweep", "next"])
def test_every_way_the_snapshot_goes_takes_the_leftovers_with_it(tmp_path, how):
    host = _Host(tmp_path).updated()
    host.live()
    _stale(host)
    if how == "forget":
        r = host.run("rollback", "--forget", typed="forget")
        assert r.returncode == 0, r.stdout + r.stderr
    elif how == "sweep":
        host.age(8)
        r = host.run("__prev_data_sweep")
        assert r.stdout.startswith("dropped "), r.stdout + r.stderr
    else:
        _next(host, "5.0.1")
        r = host.run("__post_update", "0")
        assert r.returncode == 0, r.stdout + r.stderr
    assert not host.snap.exists() and _left(host) == [], _left(host)


@pytest.mark.parametrize("journal", [False, True])
def test_a_directory_cut_off_between_two_renames_comes_back_with_the_snapshot_going(tmp_path, journal):
    """Обрыв (SIGKILL) между уходом нынешнего каталога в «.prev-data-out» и приходом прежнего:
    это единственная копия нынешнего — снятие снимка возвращает её на место, а не стирает.
    Журнал возврата лежит — `--forget` сначала доводит возврат: каталог — по снимку."""
    host = _Host(tmp_path).updated()
    _migrated(host)
    # первый каталог целиком, который уходит в сторону, — свой экземпляр резолвера пользователей
    adm = host.d["USERS_DNS_DIR"]
    now = _files(adm)
    (tmp_path / "kill-once").write_text("", encoding="utf-8")
    _hook(host, f'mv() {{ if [[ "${{@: -1}}" == *.prev-data-out && -e "{tmp_path}/kill-once" ]]; then '
                f'rm -f "{tmp_path}/kill-once"; command mv "$@"; kill -KILL $$; fi; command mv "$@"; }}')
    host.rollback()
    assert not adm.exists() and (adm.parent / f".{adm.name}.prev-data-out").is_dir(), "обрыв не там, где нужно"
    if not journal:
        (host.rootdir / "prev-return").unlink()
    r = host.run("rollback", "--forget", typed="forget")
    assert r.returncode == 0, r.stdout + r.stderr
    assert adm.is_dir() and _left(host) == [], _left(host)
    if journal:
        assert host.host_files() == host.host_before and not host.snap.exists()
    else:
        assert _files(adm) == now


def test_uninstall_takes_the_snapshot_down_through_the_one_function():
    """Снятие установки уносит каталог кода со снимком, а каталоги «рядом» лежат вне его."""
    m = re.search(r"^cmd_uninstall\(\) \{.*?^\}$", flat(), re.S | re.M)
    assert m
    body = m.group(0)
    assert "prev_data_gone" in body and body.index("prev_data_gone") < body.index('rm -rf "$INSTALL_DIR"')


# ── 7. срок запуска службы хоста ────────────────────────────────────────────

@pytest.mark.parametrize("role", ["server", "gateway"])
def test_the_core_unit_carries_its_start_timeout_from_one_constant(tmp_path, role):
    units = _Units(tmp_path, flat(), role=role)
    assert units.run.returncode == 0, units.run.stderr
    assert units.values("core", "TimeoutStartSec") == ["15min"], units.text("core")
    parts = (ROOT / "install" / "lib" / "parts.sh").read_text(encoding="utf-8")
    assert re.findall(r"(?m)^TimeoutStartSec=.*$", parts) == ["TimeoutStartSec=$start_timeout"]
    assert len(re.findall(r'(?m)^\s*local start_timeout="15min"$', parts)) == 1
    assert "15min" not in parts.replace('local start_timeout="15min"', ""), "значение срока записано не в одном месте"


# ── 8. база ─────────────────────────────────────────────────────────────────

def test_a_companion_of_the_new_database_missing_from_the_snapshot_goes(tmp_path):
    host = _Cross(tmp_path).sealed()
    assert (host.data / "bot.db-journal").exists()
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (host.data / "bot.db-journal").exists() and host.state()["db"] == host.before["db"]


def test_a_database_the_snapshot_has_none_of_goes(tmp_path):
    host = _Cross(tmp_path).sealed()
    meta = host.snap / "meta"
    meta.write_text("".join(ln + "\n" for ln in meta.read_text(encoding="utf-8").splitlines()
                            if not re.match(r"^SHA=\S+ db/", ln)), encoding="utf-8")
    shutil.rmtree(host.snap / "db"); (host.snap / "db").mkdir()
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(host.data.glob("*.db*")) == []
