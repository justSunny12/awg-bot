"""`awg-bot update`: отметка работающего установщика (`update-running` с его pid)
снимается любым выходом первой половины до передачи второй — «нет» на вопросе о
паре серверов, отказ, прерывание на вопросе (Ctrl+C). Порядок обновления прежний:
замок и отметка — первыми, вопросы — после.

Прогоняется настоящая cmd_update (обвязка test_update_signature) с настоящими
update_lock и update_mark_clear; вопрос о паре задаётся в псевдотерминале.

Цена ошибки: после Ctrl+C на вопросе в update-running остаётся мёртвый pid — бот
и шаг набора читают отметку чужого, давно ушедшего установщика.
"""
from __future__ import annotations

import pytest

from tests.unit import test_update_signature as sig

pytestmark = pytest.mark.unit

WARN = "Пара с сервером «Beta» останется, но резерв работать не будет"


def _run(tmp_path, monkeypatch, *, typed: str, extra: dict | None = None, clear: bool = True):
    stage = sig.Stage(tmp_path, keys=False)
    (tmp_path / "tmpdir").mkdir(exist_ok=True)
    (tmp_path / "data").mkdir(exist_ok=True)
    funcs = (*sig.FUNCS, "reserve_after_note", "reserve_after_gate", "update_lock")
    monkeypatch.setattr(sig, "FUNCS", (*funcs, "update_mark_clear") if clear else funcs)
    env = {"BASH_FUNC_bot_tool%%": f'() {{ echo "{WARN}"; return 0; }}', "UPDATE_LOCK": str(tmp_path / "update.lock"),
           **(extra or {})}
    return stage, stage.run(env=env, typed=typed)


def _mark(tmp_path):
    return tmp_path / "data" / "update-running"


def test_the_mark_is_set_by_the_lock_and_left_without_the_clear(tmp_path, monkeypatch):
    """Сторож сторожа: без update_mark_clear (заглушка обвязки) отметка остаётся — её ставит замок."""
    _stage, r = _run(tmp_path, monkeypatch, typed="n", clear=False)
    assert "LOG обновление отменено" in r.stdout, r.stdout + r.stderr
    assert _mark(tmp_path).exists(), "условие: замок не поставил отметку"


def test_a_no_on_the_pair_question_clears_the_mark(tmp_path, monkeypatch):
    stage, r = _run(tmp_path, monkeypatch, typed="n")
    assert r.returncode == 0 and "LOG обновление отменено" in r.stdout, r.stdout + r.stderr
    assert stage.stopped() == [], "сервис тронут после «нет»"
    assert not _mark(tmp_path).exists(), "отметка установщика осталась после «нет»"


def test_an_interrupt_on_the_pair_question_clears_the_mark(tmp_path, monkeypatch):
    """Ctrl+C на вопросе: прерывание вместо ответа (read получает SIGINT)."""
    stage, r = _run(tmp_path, monkeypatch, typed="y", extra={"BASH_FUNC_read%%": "() { kill -INT $$; }"})
    assert r.returncode != 0, r.stdout + r.stderr
    assert stage.stopped() == [], "сервис тронут после прерывания"
    assert not _mark(tmp_path).exists(), "Ctrl+C на вопросе оставил мёртвый pid в update-running"


def test_a_refusal_before_the_questions_clears_the_mark(tmp_path, monkeypatch):
    """Отказ до вопросов (архива нет) — тоже выход до второй половины."""
    stage, _r = _run(tmp_path, monkeypatch, typed="y")
    stage.tgz.unlink()
    r = stage.run(env={"UPDATE_LOCK": str(tmp_path / "update.lock")}, typed=None)
    assert r.returncode == 1 and "DIE" in r.stderr, r.stdout + r.stderr
    assert not _mark(tmp_path).exists()
