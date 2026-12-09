"""install/routing-link-setup.sh: отказ `awg-quick up` в --apply (и в смене ключей, сопряжении, которые
идут им же) возвращает конфиг стороны сервера к прежнему — не было его, он снят; был — вернулся, и линк
переподнят на нём.

Цена ошибки: сторона сервера без поднятого линка и без стороны шлюза (её ключ был только в памяти) —
повтор --apply отвечал «линк уже настроен» кодом 0 на половину линка, а смена ключей оставляла слот
без прежних ключей, на которых шлюз ещё стоит.
"""
from __future__ import annotations

import pytest

from tests5.kit.shell import fake_cmd
from tests5.scripts.links.test_link_script_join import _Vps
from tests5.scripts.links.test_link_script_rekey import VPS_LIVE

pytestmark = pytest.mark.unit


def _up(vps: _Vps, *, fails: bool) -> None:
    fake_cmd(vps.bin / "awg-quick",
             f'echo "awg-quick $*" >> {vps.log}\n' + ('[ "$1" = up ] && exit 1\n' if fails else "") + "exit 0\n")


def test_a_first_apply_that_does_not_come_up_leaves_no_half_link_and_the_retry_goes_on(tmp_path):
    vps = _Vps(tmp_path, live=False)
    _up(vps, fails=True)
    r = vps.run("--apply")
    assert r.returncode != 0, r.stdout + r.stderr
    assert not vps.conf.exists(), "сторона сервера осталась без стороны шлюза"
    _up(vps, fails=False)
    r = vps.run("--apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert vps.conf.exists() and vps.gw.exists()
    assert "awg-quick up awglink" in vps.calls()


def test_a_rekey_that_does_not_come_up_puts_the_previous_server_side_back(tmp_path):
    vps = _Vps(tmp_path, live=True)
    _up(vps, fails=True)
    r = vps.run("--rekey")
    assert r.returncode != 0, r.stdout + r.stderr
    assert vps.conf.read_text(encoding="utf-8").rstrip("\n") == VPS_LIVE.rstrip("\n")
    assert oct(vps.conf.stat().st_mode)[-3:] == "600"
    assert vps.calls().count("awg-quick up awglink") == 2, "линк не переподнят на прежнем конфиге"
