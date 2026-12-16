"""awg-bot.sh: пара выпуска прежней версии едет с её кодом и возвращается с ним.

Пару выпуска (`.release`: архив, подпись, version) обновление заменяет парой новой
версии, а возврат кода снимает пару снятой версии. Поэтому вторая половина до замены
кладёт копию прежней пары в каталог прежнего кода (`.prev-release`): она едет с ним
(`.prev-code` → `.hold-code` → `code/` снимка), и каждый путь возврата — сторож, откат
набора, `rollback` со снимком, ловушка второй половины — кладёт её на место; пара
чужой версии не кладётся; доводка возврата по журналу пару не ломает.

Цена ошибки: после любого отката `awg-bot gw-kit` отказывает — шлюз без доступа к
GitHub не подключить до следующего удачного обновления; пара чужой версии — набор,
который установщик шлюза отвергнет по версии; копия, оставшаяся в каталоге установки,
— мусор в коде следующего обновления. Набор собирается настоящей проверкой пары
(`tools/gwkit.release_pair`); обвязка хоста — test_update_prev_data.py.
"""
from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from awgbot.core import verify
from tests5.kit.shell import core_globals, etc_globals, flat, put_core_env
from tests5.scripts.update.test_cli_script import _extract_func, return_part, update_plan
from tests5.scripts.update.test_return_journal import _killed
from tests5.scripts.update.test_return_settle import _cut, _start
from tests5.scripts.update.test_update_guard import _exe
from tests5.scripts.update.test_update_post_reboot import _boot, _reboot_at
from tests5.scripts.update.test_update_prev_data import OLD, _Cross, _next
from tools import gwkit

pytestmark = pytest.mark.unit

SIG_OLD = b"DUMMY old signature"


def _old_pair(host: _Cross, version: str) -> dict[str, bytes]:
    """Пара, которую положило прошлое обновление: архив версии `version`, подпись, version."""
    return _pair_in(host.inst, version)


def _pair_in(inst: Path, version: str) -> dict[str, bytes]:
    rel = inst / ".release"
    rel.mkdir(mode=0o700)
    _archive(rel / "awg-bot.tgz", version)
    (rel / "awg-bot.tgz.sig").write_bytes(SIG_OLD)
    (rel / "version").write_text(f"{version}\n", encoding="utf-8")
    return _pair_of(rel)


def _archive(path: Path, version: str) -> Path:
    """Архив выпуска: версия поставки там, где её ищет проверка пары."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        raw = f'__version__ = "{version}"\n'.encode()
        ti = tarfile.TarInfo(verify.VERSION_FILE); ti.size = len(raw); tar.addfile(ti, io.BytesIO(raw))
    path.write_bytes(buf.getvalue())
    return path


def _pair_of(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir())}


def _env(host: _Cross, version: str | None = None) -> dict[str, str]:
    """Архив новой версии с принятой подписью — release_keep заменит им пару."""
    dl = host.tmp / "dl"; dl.mkdir(exist_ok=True)
    tgz = _archive(dl / "awg-bot.tgz", version or host.new)
    (dl / "awg-bot.tgz.sig").write_bytes(b"DUMMY new signature")
    return {"AWG_UPDATE_TGZ": str(tgz), "AWG_UPDATE_SIG": "1"}


def _line(tmp_path: Path, **kw) -> tuple[_Cross, dict[str, bytes]]:
    """Обновление 5.0.0 → 5.0.1 внутри линии совместимости (без снимка), пара 5.0.0 лежала."""
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    old = _old_pair(host, "5.0.0")
    host.post_update(env=_env(host), **kw)
    return host, old


def _kit_is_of(host: _Cross, version: str, old: dict[str, bytes]) -> None:
    """Пара на месте — прежняя байт в байт, копии в каталоге установки нет, набор шлюза собирается."""
    assert _pair_of(host.inst / ".release") == old, "на месте не пара прежней версии"
    assert not (host.inst / ".prev-release").exists(), "копия пары осталась в каталоге установки"
    code, sig = gwkit.release_pair(host.inst, gwkit.install_version(host.inst))
    assert verify.archive_version(io.BytesIO(code)) == version and sig == SIG_OLD


# ── копия едет с кодом ───────────────────────────────────────────────────────

def test_every_update_keeps_the_old_pair_next_to_the_old_code(tmp_path):
    host, old = _line(tmp_path)
    copy = host.inst / ".prev-code" / ".prev-release"
    assert _pair_of(copy) == old and copy.stat().st_mode & 0o777 == 0o700
    assert (host.inst / ".release" / "version").read_text(encoding="utf-8") == "5.0.1\n", "пару не заменила новая"
    assert not (host.inst / ".prev-code" / ".prev-release.part").exists()


def test_a_pair_of_another_version_is_not_copied(tmp_path):
    """Пара не прежней версии (прошлая запись сорвалась) прежнему коду не годится."""
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    _old_pair(host, "4.9.9")
    host.post_update(env=_env(host))
    assert not (host.inst / ".prev-code" / ".prev-release").exists()
    host.guard()
    assert host.whose() == "old" and not (host.inst / ".release").exists()


def test_without_an_old_pair_there_is_no_copy_and_no_pair_after_the_return(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    host.post_update(env=_env(host))
    assert not (host.inst / ".prev-code" / ".prev-release").exists()
    host.guard()
    assert host.whose() == "old" and not (host.inst / ".release").exists()


def test_a_half_copy_from_a_cut_run_is_replaced_whole(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    old = _old_pair(host, "5.0.0")
    stale = host.inst / ".prev-code" / ".prev-release.part"; stale.mkdir()
    (host.inst / ".prev-code" / ".prev-release").mkdir()
    host.post_update(env=_env(host))
    assert not stale.exists() and _pair_of(host.inst / ".prev-code" / ".prev-release") == old


# ── четыре пути возврата ─────────────────────────────────────────────────────

def test_the_guard_brings_the_old_pair_back(tmp_path):
    host, old = _line(tmp_path)
    host.guard()                                         # отметки нет — откат на 5.0.0
    assert host.whose() == "old"
    _kit_is_of(host, "5.0.0", old)


def test_a_set_revert_brings_the_old_pair_back(tmp_path):
    host, old = _line(tmp_path, hold=True)
    host.mark(host.new)
    host.guard("--alive")                                # шаг набора на связи — прежнее в удержании
    assert _pair_of(host.inst / ".hold-code" / ".prev-release") == old, "копия не уехала с кодом"
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old"
    _kit_is_of(host, "5.0.0", old)


def test_rollback_from_a_sealed_snapshot_brings_the_old_pair_back(tmp_path):
    host = _Cross(tmp_path)                              # переход через версию совместимости: снимок данных
    old = _old_pair(host, OLD)
    host.post_update(env=_env(host))
    host.mark(host.new)
    host.guard("--alive")
    host.live()
    assert _pair_of(host.snap / "code" / ".prev-release") == old, "копия не уехала в снимок с кодом"
    r = host.run("rollback", typed="rollback")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old" and not host.snap.exists()
    _kit_is_of(host, OLD, old)


def test_a_failed_second_half_keeps_the_old_pair_and_leaves_no_copy(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    old = _old_pair(host, "5.0.0")
    with (tmp_path / "hook.sh").open("a", encoding="utf-8") as f:
        f.write('ensure_host_autostart() { die "DUMMY: шаг отказал"; }\n')
    r = host.run("__post_update", "0", env=_env(host))
    assert r.returncode == 1, r.stdout + r.stderr
    assert host.whose() == "old"
    _kit_is_of(host, "5.0.0", old)


# ── копия чужой версии, повтор шага ─────────────────────────────────────────

def test_a_copy_of_another_version_is_not_put_back(tmp_path):
    host, _old = _line(tmp_path)
    (host.inst / ".prev-code" / ".prev-release" / "version").write_text("4.9.9\n", encoding="utf-8")
    host.guard()
    assert host.whose() == "old"
    assert not (host.inst / ".release").exists() and not (host.inst / ".prev-release").exists()


def test_a_lost_copy_leaves_no_pair_as_before(tmp_path):
    host, _old = _line(tmp_path)
    shutil.rmtree(host.inst / ".prev-code" / ".prev-release")
    host.guard()
    assert host.whose() == "old" and not (host.inst / ".release").exists()


@pytest.mark.parametrize("cut", ["prev_release_restore", "prev_units_restore"],
                         ids=["before-the-pair", "after-the-pair"])
def test_the_settle_after_a_cut_return_keeps_the_old_pair(tmp_path, cut):
    host, old = _line(tmp_path)
    _cut(host, cut, "__update_guard")
    _start(host)
    assert host.whose() == "old" and not (host.rootdir / "prev-return").exists()
    _kit_is_of(host, "5.0.0", old)


def test_the_settle_after_a_cut_inside_the_pair_step_keeps_the_old_pair(tmp_path):
    host, old = _line(tmp_path)
    _killed(host, 'mv() { if [[ "${2:-}" == "$INSTALL_DIR/.release" ]]; then kill -9 $$; fi; command mv "$@"; }',
            "__update_guard")
    assert (host.inst / ".prev-release").is_dir() and not (host.inst / ".release").exists()
    _start(host)
    _kit_is_of(host, "5.0.0", old)


# ── подсказка набора без пары ───────────────────────────────────────────────

def test_refusals_do_not_send_to_a_release_the_server_is_already_on():
    """После отката сервер стоит на выпуске: «обнови до выпуска» — не путь, путь — обновление или установка."""
    for words in (gwkit.HINT, gwkit.NO_PAIR):
        assert "до выпуска" not in words, words


# ── остаток пары, перевыпуск, ссылки, уборка, шлюз, набор, прочие пути ─────────

def test_a_pair_left_without_its_version_by_a_cut_cleanup_gives_way_to_the_copy(tmp_path):
    host, old = _line(tmp_path)
    _cut(host, "prev_release_restore", "__update_guard")
    (host.inst / ".release" / "version").unlink()          # уборка пары снятой версии оборвалась посреди
    _start(host)
    _kit_is_of(host, "5.0.0", old)


def test_without_a_copy_a_pair_without_its_version_goes(tmp_path):
    host, _old = _line(tmp_path)
    shutil.rmtree(host.inst / ".prev-code" / ".prev-release")
    (host.inst / ".release" / "version").unlink()
    host.guard()
    assert host.whose() == "old" and not (host.inst / ".release").exists()


def test_the_copy_lies_over_a_pair_of_the_same_number(tmp_path):
    """Выпуск, перевыпущенный под тем же номером, — другой архив: на место ложится тот, которым ставился код."""
    host, old = _line(tmp_path)
    rel = host.inst / ".release"
    _archive(rel / "awg-bot.tgz", "5.0.0")
    (rel / "awg-bot.tgz.sig").write_bytes(b"DUMMY other signature")
    (rel / "version").write_text("5.0.0\n", encoding="utf-8")
    host.guard()
    _kit_is_of(host, "5.0.0", old)


def test_the_copy_is_hard_links_and_keeps_the_old_bytes(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    old = _old_pair(host, "5.0.0")
    ino = (host.inst / ".release" / "awg-bot.tgz").stat().st_ino
    host.post_update(env=_env(host))
    copy = host.inst / ".prev-code" / ".prev-release"
    assert (copy / "awg-bot.tgz").stat().st_ino == ino, "копия не ссылкой"
    assert _pair_of(copy) == old and copy.stat().st_mode & 0o777 == 0o700


def test_where_links_do_not_work_the_copy_is_a_plain_one(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    old = _old_pair(host, "5.0.0")
    _exe(host.bin / "cp", '#!/bin/sh\nif [ "$1" = "-al" ]; then mkdir -p "$3" && : > "$3/DUMMY"; exit 1; fi\n'
                          'exec /bin/cp "$@"\n')
    host.post_update(env=_env(host))
    assert _pair_of(host.inst / ".prev-code" / ".prev-release") == old


@pytest.mark.parametrize("part", [".prev-release.part", ".prev-units.part"])
def test_a_half_copy_does_not_stay_in_the_install_after_a_return(tmp_path, part):
    host, _old = _line(tmp_path)
    (host.inst / ".prev-code" / part).mkdir()
    host.guard()
    assert host.whose() == "old" and not (host.inst / part).exists()


def test_a_gateway_keeps_neither_a_copy_nor_a_pair(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    put_core_env(host.etc, "gateway")
    _old_pair(host, "5.0.0")                               # пара, оставшаяся от чего угодно
    host.post_update(env=_env(host))
    assert not (host.inst / ".prev-code" / ".prev-release").exists() and not (host.inst / ".release").exists()
    host.guard()
    assert host.whose() == "old"
    assert not (host.inst / ".release").exists() and not (host.inst / ".prev-release").exists()


def test_a_revert_of_a_two_step_set_brings_the_pair_of_the_first_old_version(tmp_path):
    host, old = _line(tmp_path, hold=True)
    host.mark(host.new)
    host.guard("--alive")
    _next(host, "5.0.2")
    host.post_update(hold=True, env=_env(host, "5.0.2"))
    host.mark("5.0.2")
    host.guard("--alive")
    assert (host.inst / ".release" / "version").read_text(encoding="utf-8") == "5.0.2\n"
    r = host.run("__update_revert")
    assert r.returncode == 0, r.stdout + r.stderr
    assert host.whose() == "old"
    _kit_is_of(host, "5.0.0", old)


def test_a_reboot_in_the_second_half_brings_the_old_pair_back_at_service_start(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    old = _old_pair(host, "5.0.0")
    _reboot_at(host, "ensure_host_autostart")
    assert _boot(host).returncode == 0
    assert host.whose() == "old"
    _kit_is_of(host, "5.0.0", old)


def test_a_wipe_keeps_the_pair_of_the_code_it_leaves(tmp_path):
    host = _Cross(tmp_path, new="5.0.1", prev="5.0.0", floor="5.0.0")
    _old_pair(host, "5.0.0")
    r = host.run("__post_update", "1", env=_env(host))
    assert r.returncode == 1, r.stdout + r.stderr
    assert host.whose() == "new" and (host.inst / ".release" / "version").read_text(encoding="utf-8") == "5.0.1\n"


# ── вырезкой функций: ловушка первой половины, версия кода не прочитана ────────

def _sh(tmp_path: Path, inst: Path, tail: str) -> subprocess.CompletedProcess:
    src = flat()
    funcs = ["core_get", "install_role", "is_gateway_role", "venv_path_ok", "venv_rollback", "sbin_copies",
             "sbin_copy_sync", "tree_version", "prev_units_restore", "prev_release_restore", "restore_prev_code",
             "update_work_drop", "update_rescue"]
    prog = "\n".join([
        f'INSTALL_DIR="{inst}"; SERVICE=awg-bot; PREV_RELEASE=.prev-release; PREV_UNITS=.prev-units',
        etc_globals(tmp_path, etc=tmp_path / "etc"), "DATA_DIR=/x", core_globals(tmp_path), return_part(src, tmp_path),
        'warn() { echo "WARN $*"; }', 'log() { echo "LOG $*"; }', "systemctl() { :; }",
        *(_extract_func(src, f) for f in funcs if f"\n{f}() {{" in src),
        tail,
    ])
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=10,
                          env={"PATH": "/usr/bin:/bin"})


def test_the_first_half_trap_leaves_the_pair_of_the_old_code(tmp_path):
    inst = tmp_path / "opt"
    put_core_env(tmp_path / "etc", "server")
    prev = inst / ".prev-code"
    for root, ver in ((inst, "5.0.1"), (prev, "5.0.0")):
        (root / "awgbot").mkdir(parents=True)
        (root / "awgbot" / "__version__.py").write_text(f'__version__ = "{ver}"\n', encoding="utf-8")
        (root / "awgbot" / "__main__.py").write_text("", encoding="utf-8")
        (root / "awg-bot.sh").write_text(ver, encoding="utf-8")
    old = _pair_in(inst, "5.0.0")
    r = _sh(tmp_path, inst, f'UPDATE_PREV="{prev}"; {update_plan()}; false; update_rescue')
    assert (inst / "awg-bot.sh").read_text(encoding="utf-8") == "5.0.0", r.stdout + r.stderr
    assert _pair_of(inst / ".release") == old and not (inst / ".prev-release").exists()


def test_an_unread_version_of_the_returned_code_touches_neither_the_pair_nor_the_copy(tmp_path):
    inst = tmp_path / "opt"; (inst / "awgbot").mkdir(parents=True)
    old = _pair_in(inst, "5.0.1")
    shutil.copytree(inst / ".release", inst / ".prev-release")
    (inst / ".prev-release" / "version").write_text("5.0.0\n", encoding="utf-8")
    r = _sh(tmp_path, inst, 'prev_release_restore "$INSTALL_DIR"')
    assert r.returncode == 0, r.stderr
    assert _pair_of(inst / ".release") == old and (inst / ".prev-release").is_dir()
    assert r.stdout.count("WARN ") == 1, r.stdout
