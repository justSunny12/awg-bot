"""Метка отказа первой половины обновления (`update-first-failed`) у агента: чтение снимает
её с первого раза, версия — первое слово, пустая метка — пустая версия.

Цена ошибки: метка, пережившая чтение, — каждый следующий старт гасит ожидание итога
настоящего обновления; хвост строки в версии — чужие слова в уведомлении.
"""
from __future__ import annotations

import pytest

from awgbot.agent.updates._host.marks import FIRST_FAILED, Marks
from awgbot.agent.updates.store import PENDING, Store


@pytest.mark.parametrize("text, got", [("5.0.1\n", "5.0.1"), ("\n", ""), ("5.0.1 DUMMY tail\n", "5.0.1")])
def test_taking_the_mark_reads_the_version_and_removes_it(tmp_path, text, got):
    (tmp_path / FIRST_FAILED).write_text(text, encoding="utf-8")
    marks = Marks(tmp_path)
    assert marks.first_failed_take() == got
    assert not (tmp_path / FIRST_FAILED).exists()
    assert marks.first_failed_take() is None, "метка снята не с первого раза"


def test_the_start_takes_the_mark_even_without_an_awaited_update(u):
    """Ожидаемого обновления нет (отметку ожидания уже сняли или её не было) — метка всё равно снимается
    на старте: иначе она погасила бы ожидание итога следующего, настоящего обновления."""
    u.p.marks.put(FIRST_FAILED, "5.0.1\n")
    u.st.start(after_listen=False)
    assert not u.p.marks.has(FIRST_FAILED), "метка пережила старт без ожидаемого обновления"
    assert not {k for k, _ in u.st.events.kinds()} & {"evt_softwareUpdate_applied", "evt_softwareUpdate_not_applied"}


# ── новая попытка установщика снимает метку прошлой ──────────────────────────

def test_a_failed_first_half_then_a_successful_attempt_clears_the_marks_without_events(make):
    """Первая половина отказала до остановки службы — процесс тот же, метка лежит; повтор (догон сервером) ставит
    выпуск и перезапускает агента: метку прошлой попытки снимает новая, взявшая замок."""
    from ._make import NEWER, VERSION, accept_apply, bare, release_as
    u = make(role="gateway")
    u.p.gh.add(VERSION)
    u.p.gh.add(NEWER)
    u.api.check()
    t = next(r for r in u.api.releases() if bare(r.tag) == NEWER)
    accept_apply(u.p)
    u.api.apply(t)
    u.p.marks.put(FIRST_FAILED, NEWER + "\n")
    u.api.apply(t)
    assert not u.p.marks.has(FIRST_FAILED)
    assert Store(u.st.kernel).get(PENDING)
    release_as(u.monkeypatch, NEWER)
    u.restart()
    u.st.start(after_listen=False)
    assert not Store(u.st.kernel).get(PENDING)
    assert not u.p.marks.has(FIRST_FAILED)
    assert u.st.events.kinds() == []


def test_the_stand_installer_drops_the_old_mark_only_when_it_takes_the_lock(tmp_path):
    import hashlib
    import tempfile

    from awgbot.agent.kernel.host import HostRefused
    from tests5.bot.screens.kit.host_gw_update import Installer, archive
    data = archive("5.0.2")
    inst = Installer(data=tmp_path, busy=True)
    (tmp_path / FIRST_FAILED).write_text("5.0.2\n", encoding="utf-8")
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.flush()
        with pytest.raises(HostRefused):
            inst.apply(f.fileno(), "", "", hashlib.sha256(data).hexdigest())
        assert (tmp_path / FIRST_FAILED).exists(), "замок не взят, а метка прошлой попытки снята"
        inst.busy = False
        inst.apply(f.fileno(), "", "", hashlib.sha256(data).hexdigest())
    assert not (tmp_path / FIRST_FAILED).exists(), "новая попытка не сняла метку прошлой"
