"""Снимок данных и возврат на прежнюю версию берут из /root только выданные стороны линков шлюзов, которые пишет
продукт (`gw-<линк>.conf`, линк — `awglink…`, с хвостами смены ключей). Файл администратора с похожим именем
(`gw-office.conf` — его туннель до офиса) в снимок не идёт, возврат его не удаляет и к прежнему виду не возвращает.

Цена ошибки: откат обновления — ручной, сторожем или откатом набора — молча стирает или откатывает чужой конфиг
с закрытым ключом.
"""
from __future__ import annotations

import pytest

from tests5.scripts.update.test_rollback_host_state import _Net
from tests5.scripts.update.test_update_prev_data import _files

pytestmark = pytest.mark.unit

OFFICE = "[Interface]\nPrivateKey = DUMMY\n\n[Peer]\nPublicKey = DUMMY-OFFICE\nEndpoint = 198.51.100.7:51820\n"


def test_a_foreign_file_in_root_is_left_out_of_the_snapshot_and_alone_on_the_return(tmp_path):
    host = _Net(tmp_path)
    office = host.root / "gw-office.conf"
    office.write_text(OFFICE, encoding="utf-8")
    host = host.updated()
    assert "gw-office.conf" not in _files(host.snap / "gw") and "gw-awglink.conf" in _files(host.snap / "gw")
    host.live()
    office.write_text(OFFICE + "# DUMMY edited after the update\n", encoding="utf-8")
    later = host.root / "gw-office2.conf"
    later.write_text(OFFICE, encoding="utf-8")
    r = host.rollback()
    assert r.returncode == 0, r.stdout + r.stderr
    assert office.read_text(encoding="utf-8").endswith("# DUMMY edited after the update\n")
    assert later.read_text(encoding="utf-8") == OFFICE
