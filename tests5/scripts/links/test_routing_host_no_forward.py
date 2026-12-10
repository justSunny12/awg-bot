"""install/routing-host-setup.sh не ставит и не снимает разрешений пересылки в чужой цепочке FORWARD:
их единственный хозяин — служба хоста (ставит при чужом запрете, возвращает тактом), снимает их
удаление установки. Прочие строки FORWARD скрипта (снятие отказа DoT прежних выпусков) — не
разрешения и под правило не попадают.

Цена ошибки: два хозяина одной строки — откат транзита снимает разрешение, которое держит служба
хоста, и пользователи под ufw или docker без интернета до её такта; вставка скрипта без номера
ставит строку не туда, где её держит служба хоста.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests5.kit.shcases import host as H
from tests5.kit.shkit import run_case

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[3] / "install" / "routing-host-setup.sh"
PERMIT = re.compile(r"FORWARD\b.*-j ACCEPT")


@pytest.mark.parametrize("case", [c for c in H.CASES if c.name.split(".")[0] in ("apply", "rollback", "plan")],
                         ids=lambda c: c.name)
def test_no_mode_of_the_script_touches_forward_permits(case, tmp_path):
    snap = run_case(case, tmp_path)
    touched = [c["cmd"] for c in snap["calls"] if PERMIT.search(c["cmd"])]
    assert touched == [], touched


def test_the_script_text_has_no_forward_permit_command():
    code = [ln for ln in SCRIPT.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#")]
    assert [ln for ln in code if PERMIT.search(ln)] == []
