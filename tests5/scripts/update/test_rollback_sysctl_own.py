"""Раздел параметров ядра в снимке данных сервера — только свой файл `99-awg-bot.conf` (его пишет
awg-server-init.sh). Файл другого установщика AmneziaWG в том же каталоге в снимок не идёт, возврат его не
удаляет (заведённый после снимка) и не откатывает (правленый после снимка), `sysctl -p` по нему не зовётся.

Цена ошибки: шаблон по «awg» в имени захватывал чужой файл — откат стирал или возвращал к прошлому виду
параметры ядра, которыми владеет другой хозяин хоста.
"""
from __future__ import annotations

import pytest

from tests5.scripts.update.test_rollback_host_files import SYSCTL, _Host
from tests5.scripts.update.test_update_prev_data import _files

pytestmark = pytest.mark.unit

FOREIGN = "99-amneziawg.conf"
FOREIGN_TEXT = "DUMMY net.ipv4.conf.all.src_valid_mark=1\n"


def test_a_foreign_file_with_awg_in_its_name_stays_out_of_the_snapshot(tmp_path):
    host = _Host(tmp_path)
    host.put(host.d["SYSCTL_D_DIR"] / FOREIGN, FOREIGN_TEXT)
    host.post_update()
    assert _files(host.snap / "host" / "sysctl") == {"99-awg-bot.conf": SYSCTL.encode()}


@pytest.mark.parametrize("before", [False, True], ids=["appeared-after", "edited-after"])
def test_the_return_leaves_the_foreign_file_as_it_is_and_brings_back_its_own(tmp_path, before):
    host = _Host(tmp_path)
    sysd = host.d["SYSCTL_D_DIR"]
    if before:
        host.put(sysd / FOREIGN, FOREIGN_TEXT)
    host.updated()
    host.live()
    host.put(sysd / FOREIGN, FOREIGN_TEXT + "DUMMY net.core.rmem_max=1\n")
    host.put(sysd / "99-awg-bot.conf", SYSCTL + "net.ipv4.conf.all.rp_filter=2\n")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (sysd / FOREIGN).read_text(encoding="utf-8") == FOREIGN_TEXT + "DUMMY net.core.rmem_max=1\n"
    assert (sysd / "99-awg-bot.conf").read_text(encoding="utf-8") == SYSCTL
    did = host.did()
    assert f"sysctl -q -p {sysd}/99-awg-bot.conf" in did and not [c for c in did if FOREIGN in c], did
