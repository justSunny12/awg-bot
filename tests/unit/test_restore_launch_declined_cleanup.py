"""Служба хоста не приняла запуск восстановления: подготовленное не задерживается. Копия
с ключами на месте восстановления (`restore-pending.tgz.enc`) и план рядом с ней
убираются и у кнопки в чате, и у `restore_start` договора — так же, как их убирает отказ
от вопроса (`restore_drop`); отложенный вопрос договора остаётся (кнопку можно нажать
снова), у кнопки — закрыт, как прежде.

Цена ошибки: обновление стартовало между проверкой замка в боте и вызовом службы хоста —
человек видит «не запущено», а шифрованная копия со всей базой и ключами лежит в каталоге
копий до следующего восстановления из чата.
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups import _restore
from awgbot.agent.backups import model as bm
from awgbot.bot.handlers import restore as rs
from awgbot.common import config as cfg
from awgbot.domain.notices import fleet as nf
from awgbot.domain.selfupdate import marks
from awgbot.proto.errors import ApiError
from tests.backupsstand import Stand
from tests.conftest import FakeBot, FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.unit

FP = "aaaaaaaaaaaa"


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path)
    yield s
    s.close()


def test_a_refused_start_of_the_contract_takes_the_copy_and_the_plan_away(st):
    st.bk.stash(FP, b"DUMMY-copy", {"line": "same"}, "")
    st.bk.restore_prepare(FP)
    pending = st.root / "backups" / _restore.RESTORE_PENDING
    plan = st.root / "backups" / _restore.RESTORE_PLAN
    assert pending.exists() and plan.exists()
    st.w.spawn_fails = OSError("DUMMY no unit")
    with pytest.raises(ApiError) as e:
        st.bk.restore_start(FP)
    assert e.value.data["why"] == bm.LAUNCH
    assert not pending.exists() and not plan.exists(), "копия с ключами осталась на месте восстановления"
    assert st.bk.stashed(FP) is not None and st.bk.live.ready is None and st.w.running is False


def test_a_started_restore_keeps_its_copy_for_the_script(st):
    st.bk.stash(FP, b"DUMMY-copy", {"line": "same"}, "")
    st.bk.restore_prepare(FP)
    st.bk.restore_start(FP)
    assert (st.root / "backups" / _restore.RESTORE_PENDING).read_bytes() == b"DUMMY-copy"


def _cb():
    bot = FakeBot()
    msg = FakeMessage(chat_id=cfg.ADMIN_ID, user_id=cfg.ADMIN_ID, bot=bot)
    return FakeCallback(message=msg, user_id=cfg.ADMIN_ID, bot=bot), msg


async def test_a_launch_the_host_service_declined_takes_the_prepared_copy_away(services, monkeypatch):
    from awgbot.agent.updates.github.release import UpdateError
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    services.restore_stash(FP, b"DUMMY-copy", {"line": "same"}, "")

    def declined(path, release=""):
        assert (cfg.BACKUP_DIR / services.RESTORE_PENDING).exists()     # подготовка положила копию
        raise UpdateError("DUMMY-why")
    services.launch_restore = declined
    state = FakeState()
    await state.update_data(restore_fp=FP)
    cb, msg = _cb()
    await rs.run_restore(cb, services, state, FP)
    assert [s[1] for s in msg.sent if s[0] == "answer"][-1] == nf.restore_not_launched("DUMMY-why")
    assert not (cfg.BACKUP_DIR / services.RESTORE_PENDING).exists()
    assert not (cfg.BACKUP_DIR / services.RESTORE_PLAN).exists()
    assert not services._restore_running


async def test_a_launch_with_an_unknown_outcome_keeps_the_copy(services, monkeypatch):
    """Сбой не отказом службы хоста — исход неизвестен: восстановление, может быть, идёт, и
    копию ему убирать нельзя."""
    monkeypatch.setattr(marks, "install_busy", lambda: False)
    services.restore_stash(FP, b"DUMMY-copy", {"line": "same"}, "")

    def broke(path, release=""):
        raise RuntimeError("DUMMY")
    services.launch_restore = broke
    state = FakeState()
    await state.update_data(restore_fp=FP)
    cb, _ = _cb()
    with pytest.raises(RuntimeError):
        await rs.run_restore(cb, services, state, FP)
    assert (cfg.BACKUP_DIR / services.RESTORE_PENDING).exists()
