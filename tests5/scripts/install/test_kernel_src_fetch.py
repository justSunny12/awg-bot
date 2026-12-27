"""install/awg-kernel-install.sh `install`: загрузка исходников по манифесту и сверка их sha256 — прогоном скрипта
с подставными программами.

Режим `install` зовёт обновление (`install/lib/update.sh`), не служба хоста; код причины печатается по общему
правилу строк причин скриптов. Цена ошибки: из этих исходников root собирает модуль ядра и тулзы — файл, подменённый
по дороге или в кэше, становится кодом в ядре; отказ `curl` внутри `$(fetch …)` (errexit в подстановке не
наследуется) шёл дальше к сверке sha256 файла, которого нет, — человек у терминала читал «файл не тот» вместо
«не скачан».
"""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import fake_cmd
from tests5.scripts.install.test_awg_kernel_manifest import KERNEL, _lock_file

pytestmark = pytest.mark.unit

MODULE_TAG = "v3.1.20260906"
TOOLS_TAG = "v3.1.20260812"
FOREIGN = b"foreign archive"
GOOD = {"module": b"module sources", "tools": b"tools sources"}
CACHED = {"module": f"amneziawg-linux-kernel-module-{MODULE_TAG[1:]}.tar.gz",
          "tools": f"amneziawg-tools-{TOOLS_TAG[1:]}.tar.gz"}
SERVED = {"module": f"{MODULE_TAG}.tar.gz", "tools": "t.tar.gz"}      # последняя часть ссылки манифеста
each_archive = pytest.mark.parametrize("what", ["module", "tools"])


class _Host:
    """Хост с заголовками ядра и зависимостями. `built` — что на нём уже собрано по манифесту. Раздача — файлы
    каталога `net`; чего в нём нет, то curl не скачал. Сборку подставной tar обрывает, сохранив полученный архив."""

    def __init__(self, base: Path, *built: str) -> None:
        self.base, self.cache, self.net = base, base / "awg-src", base / "net"
        self.net.mkdir()
        self.cache.mkdir()
        self.unpacked = base / "unpacked"
        self.calls = base / "calls.log"
        self.bin = base / "bin"
        self.bin.mkdir()
        log = f'echo "${{0##*/}} $*" >> "{self.calls}"\n'
        fake_cmd(self.bin / "modinfo", f'{"echo 3.1.20260812" if "module" in built else "exit 1"}\n')
        fake_cmd(self.bin / "awg", "exit 1\n")
        fake_cmd(self.bin / "curl", f'{log}while [ $# -gt 1 ]; do [ "$1" = -o ] && out=$2; shift; done\n'
                                    f'cp "{self.net}/${{1##*/}}" "$out" 2>/dev/null || exit 22\n')
        fake_cmd(self.bin / "tar", f'{log}cp "$2" "{self.unpacked}"\nexit 1\n')
        for prog in ("apt-get", "make", "dkms", "modprobe", "depmod", "systemctl"):
            fake_cmd(self.bin / prog, log)
        lines = {"module": f"AWG_MODULE_TAG_BUILT={MODULE_TAG}\n", "tools": f"AWG_TOOLS_TAG_BUILT={TOOLS_TAG}\n"}
        self.state = base / "awg.state"
        self.state.write_text("".join(lines[b] for b in built), encoding="utf-8")

    def serve(self, what: str, body: bytes) -> None:
        (self.net / SERVED[what]).write_bytes(body)

    def cached(self, what: str) -> Path:
        return self.cache / CACHED[what]

    def install(self) -> subprocess.CompletedProcess:
        base = self.base
        mods = base / "lib_modules"
        build = mods / os.uname().release / "build"
        build.mkdir(parents=True)
        (build / "Makefile").write_text("", encoding="utf-8")
        src = KERNEL.read_text(encoding="utf-8")
        for old, new in (
                ('"/sys/module/$MODULE/version"', f'"{base}/none"'),
                ('"/sys/module/$MODULE/srcversion"', f'"{base}/none"'),
                ("/lib/modules/$krel/build", f"{mods}/$krel/build"),
                # права подменяются проверкой, а не запуском от root
                ('[[ "$PLAN" -eq 1 || "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"', ":")):
            assert old in src, old
            src = src.replace(old, new)
        run_me = base / "kernel.sh"
        run_me.write_text(src, encoding="utf-8")
        lock = _lock_file(base, mod_tag=MODULE_TAG, tools_tag=TOOLS_TAG)
        sums = {f"AWG_{k.upper()}_SHA256": hashlib.sha256(v).hexdigest() for k, v in GOOD.items()}
        lock.write_text("".join(f"{k}={sums.get(k, v)}\n" for k, v in (
            line.split("=", 1) for line in lock.read_text(encoding="utf-8").splitlines())), encoding="utf-8")
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", AWG_LOCK=str(lock),
                   AWG_STATE=str(self.state), SRC_CACHE=str(self.cache), DKMS_SRC_ROOT=str(base / "usr_src"))
        r = subprocess.run(["bash", str(run_me), "install"], capture_output=True, text=True, env=env, timeout=60)
        assert "curl" in self.programs(), r.stdout + r.stderr
        return r

    def programs(self) -> set[str]:
        return {line.split(" ", 1)[0] for line in self.calls.read_text(encoding="utf-8").splitlines()}


def _host_needing(base: Path, what: str) -> _Host:
    """Собрать осталось одно `what` — второй архив в прогоне не участвует."""
    return _Host(base, *({"module", "tools"} - {what}))


def test_a_failed_source_download_is_refused_with_its_own_code(tmp_path):
    """Отказ загрузки — своя причина, а не выход без строки и не «sha256 не совпал» о файле, которого нет."""
    r = _Host(tmp_path).install()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "ОШИБКА[src_fetch]]" in r.stderr and "ОШИБКА[sha_mismatch]" not in r.stderr, r.stdout + r.stderr


@each_archive
@pytest.mark.parametrize("in_cache", [False, True], ids=["empty-cache", "foreign-in-cache"])
def test_a_downloaded_archive_that_is_not_the_manifests_is_never_built(tmp_path, what, in_cache):
    host = _host_needing(tmp_path, what)
    host.serve(what, FOREIGN)
    if in_cache:
        host.cached(what).write_bytes(b"another foreign archive")
    r = host.install()
    assert r.returncode == 1 and "ОШИБКА[sha_mismatch]]" in r.stderr, r.stdout + r.stderr
    assert host.programs() == {"apt-get", "curl"}, "после несовпадения суммы сборка началась"
    assert not host.unpacked.exists()
    left = [p.name for p in host.cache.iterdir() if p.read_bytes() == FOREIGN]
    assert left == [], "скачанный чужой файл остался в кэше"


@each_archive
def test_a_foreign_archive_in_the_cache_is_replaced_before_the_build(tmp_path, what):
    """Имя файла кэша — от тега, а не от содержимого: одного имени мало, чтобы собирать из него модуль."""
    host = _host_needing(tmp_path, what)
    host.cached(what).write_bytes(FOREIGN)
    host.serve(what, GOOD[what])
    r = host.install()
    assert host.unpacked.exists(), r.stdout + r.stderr
    assert host.unpacked.read_bytes() == GOOD[what], "сборка пошла из чужого файла кэша"
    assert host.cached(what).read_bytes() == GOOD[what]
    assert "ОШИБКА[sha_mismatch]" not in r.stderr, r.stderr


def test_a_built_host_replaces_foreign_archives_in_the_cache(tmp_path):
    """Сборки не будет, но тарболы кэша уезжают шлюзу набором — и собирает из них уже он."""
    host = _Host(tmp_path, "module", "tools")
    for what, body in GOOD.items():
        host.cached(what).write_bytes(FOREIGN)
        host.serve(what, body)
    r = host.install()
    assert r.returncode == 0, r.stdout + r.stderr
    assert {what: host.cached(what).read_bytes() for what in GOOD} == GOOD, "чужой архив остался в кэше набора"
    assert host.programs() == {"curl"}, "собранный по манифесту хост пересобирают"
