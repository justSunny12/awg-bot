"""Уборка снимка данных по дальнему пределу (`__prev_data_sweep --far`): её зовёт агент шлюза, пока обычный срок
отложен (сессии с сервером нет или сервер ниже). Снимок держится сверх обычного срока до дальнего предела и уходит
после него; аргумент не по форме — отказ до чего-либо.

Цена ошибки: отрезанный от сервера шлюз держит копию базы и секретов бессрочно; либо дальний предел убирает снимок
по обычному сроку — шлюз, вернувшийся на связь после отката парка, приходит без пути назад.
"""
from __future__ import annotations

import pytest

from tests5.scripts.update.test_update_prev_data import OLD, _Cross

pytestmark = pytest.mark.unit

FAR_DAYS = 30


def _sealed(tmp_path) -> _Cross:
    host = _Cross(tmp_path)
    host.post_update()
    host.mark(host.new)
    host.guard("--alive")
    return host


def test_the_far_limit_keeps_the_snapshot_past_the_term_and_drops_it_after(tmp_path):
    host = _sealed(tmp_path)
    for days in (7.1, FAR_DAYS - 0.1):
        host.age(days)
        until = int(host.meta()["DONE"]) + FAR_DAYS * 86400
        r = host.run("__prev_data_sweep", "--far")
        assert (r.returncode, r.stdout) == (0, f"kept {OLD} {until}\n"), (days, r.stdout + r.stderr)
        assert (host.snap / "code").is_dir()
    host.age(FAR_DAYS + 0.1)
    r = host.run("__prev_data_sweep", "--far")
    assert (r.returncode, r.stdout) == (0, f"dropped {OLD}\n"), r.stdout + r.stderr
    assert not host.snap.exists() and host.whose() == "new"


def test_without_far_the_same_snapshot_goes_by_the_term(tmp_path):
    host = _sealed(tmp_path)
    host.age(7.1)
    assert host.run("__prev_data_sweep").stdout == f"dropped {OLD}\n" and not host.snap.exists()


@pytest.mark.parametrize("argv", [("--far", "--far"), ("--fra",), ("far",), ("--far", "x"), ("",)],
                         ids=["twice", "typo", "bare", "extra", "empty"])
def test_arguments_out_of_shape_are_refused_with_nothing_touched(tmp_path, argv):
    host = _sealed(tmp_path)
    host.age(FAR_DAYS + 1)
    r = host.run("__prev_data_sweep", *argv)
    assert r.returncode == 1 and r.stdout == "", r.stdout + r.stderr
    assert (host.snap / "code").is_dir()
