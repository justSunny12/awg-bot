"""Стык «скрипт поставки → служба хоста»: настоящий скрипт под подставными программами, его вывод
разбирает настоящая `core/os/scriptout.ran` — до исхода доходит код причины, который напечатал скрипт.

Порознь обе половины проверены и без этого: подставные скрипты служб печатают коды сами, а эталоны
строк скриптов не знают о разборе. Цена ошибки: скрипт пишет причину словами, разбор не находит кода —
у бота общее «скрипт отказал» вместо «линк не поднялся, прежнее возвращено», агент не знает, что
осталось на хосте.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.host.facts import PRUNE_HOWS
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done
from tests5.kit.shcases.resolver import CASES as RESOLVER
from tests5.kit.shell import fake_cmd
from tests5.kit.shkit import run_case
from tests5.scripts.install.test_awg_kernel_manifest import _run_kernel
from tests5.scripts.links.test_link_apply_up_fails import _up
from tests5.scripts.links.test_link_script_join import _Vps

pytestmark = pytest.mark.unit


def _why(code: int, out: str, err: str) -> str | None:
    return scriptout.ran(Done(code, out, err), label="seam", hows=()).why


def test_a_link_that_does_not_come_up_reaches_the_host_service_as_link_down_reverted(tmp_path):
    vps = _Vps(tmp_path, live=False)
    _up(vps, fails=True)
    r = vps.run("--apply")
    assert _why(r.returncode, r.stdout, r.stderr) == "link_down_reverted", r.stdout + r.stderr


def test_a_resolver_config_refused_by_dnsmasq_reaches_the_host_service_as_dnsmasq_test(tmp_path):
    case = next(c for c in RESOLVER if c.name == "install.test-fails")
    snap = run_case(case, tmp_path)
    assert _why(snap["rc"], "\n".join(snap["stdout"]), "\n".join(snap["stderr"])) == "dnsmasq_test", snap


VER = "3.1.20260812"


def _prune(tmp_path, **kw) -> scriptout.Ran:
    """Служба хоста зовёт скрипт ядра только режимом `prune` (`core/host/facts.awg_prune`)."""
    r = _run_kernel(tmp_path, "prune", module=VER, loaded=VER, tools=VER, built_tag="v3.1.20260906",
                    tools_built="v3.1.20260812", as_root=True, **kw)
    return scriptout.ran(Done(r.returncode, r.stdout, r.stderr), label="prune", hows=PRUNE_HOWS)


def test_prune_under_a_module_of_the_previous_sources_reaches_the_host_service_as_awg_old_loaded(tmp_path):
    ran = _prune(tmp_path, src_disk="НОВЫЙ", src_loaded="СТАРЫЙ")
    assert (ran.end, ran.why) == ("refused", "awg_old_loaded"), ran


def test_a_failed_dkms_remove_in_prune_reaches_the_host_service_as_a_dkms_remove_warning(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_cmd(bin_dir / "dkms", '#!/bin/sh\nif [ "$1" = status ]; then echo "amneziawg/1.0.0, 5.15.0, x86_64: installed"; '
                               'exit 0; fi\n[ "$1" = remove ] && exit 1\nexit 0\n')
    fake_cmd(bin_dir / "depmod", "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("DKMS_SRC_ROOT", str(tmp_path / "usr_src"))
    ran = _prune(tmp_path)
    assert (ran.end, ran.warns) == ("ok", ("dkms_remove",)), ran



def _prune_with(tmp_path, monkeypatch, dkms: str, *, tarball: bool) -> scriptout.Ran:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_cmd(bin_dir / "dkms", dkms)
    fake_cmd(bin_dir / "depmod", "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("DKMS_SRC_ROOT", str(tmp_path / "usr_src"))
    if tarball:
        cache = tmp_path / "awg-src"
        cache.mkdir(exist_ok=True)
        (cache / "amneziawg-linux-kernel-module-1.0.0.tar.gz").write_bytes(b"DUMMY")
    return _prune(tmp_path)


def test_prune_of_only_cached_tarballs_of_previous_tags_is_pruned(tmp_path, monkeypatch):
    ran = _prune_with(tmp_path, monkeypatch, "#!/bin/sh\nexit 0\n", tarball=True)
    assert (ran.end, ran.how, ran.warns) == ("ok", "pruned", ()), ran
    assert not (tmp_path / "awg-src" / "amneziawg-linux-kernel-module-1.0.0.tar.gz").exists()


def test_a_failed_dkms_remove_with_nothing_else_to_prune_is_nothing_with_a_warning(tmp_path, monkeypatch):
    dkms = ('#!/bin/sh\nif [ "$1" = status ]; then echo "amneziawg/1.0.0, 5.15.0, x86_64: installed"; '
            'exit 0; fi\n[ "$1" = remove ] && exit 1\nexit 0\n')
    ran = _prune_with(tmp_path, monkeypatch, dkms, tarball=False)
    assert (ran.end, ran.how, ran.warns) == ("ok", "nothing", ("dkms_remove",)), ran


@pytest.mark.parametrize("dkms_status, how", [
    ("amneziawg/1.0.0, 5.15.0, x86_64: installed", "pruned"),
    ("", "nothing"),
])
def test_a_clean_prune_reaches_the_host_service_as_ok_with_its_outcome(tmp_path, monkeypatch, dkms_status, how):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_cmd(bin_dir / "dkms", f'#!/bin/sh\nif [ "$1" = status ]; then echo "{dkms_status}"; fi\nexit 0\n')
    fake_cmd(bin_dir / "depmod", "#!/bin/sh\nexit 0\n")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("DKMS_SRC_ROOT", str(tmp_path / "usr_src"))
    ran = _prune(tmp_path)
    assert (ran.end, ran.how, ran.warns) == ("ok", how, ()), ran
