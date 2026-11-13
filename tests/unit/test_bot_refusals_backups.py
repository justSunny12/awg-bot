"""Слова отказов восстановления у бота — те же байты, что у прежнего пути кнопки «♻️ Восстановить».

Таблица на образцах. Прежний путь говорил словами отказа как есть: выпуск копии — словами плана
выпуска (`domain/notices/fleet`), пара занята — словами резерва, замок установки — своей строкой,
отказ службы хоста — её ответом; всё — внутри «⚠️ Восстановление не запущено: …». Договор несёт
код и данные: для каждого кода выпуска слова прежнего пути разбираются тем же разбором, что у
операции подготовки (`release_why`), и слова бота по полученным данным совпадают с исходными;
слова резерва — с шаблонами тела резерва; строка «не запущено» бота — со строкой прежнего пути.
Предел ключевой фразы бота — тот же, что у модуля копий.

Цена ошибки: администратор, нажавший «♻️ Восстановить» над агентом, слышит не то, что вчера, — или
«внутреннюю ошибку» вместо причины, по которой восстановление не начато.
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups import _crypto
from awgbot.agent.backups import model as bm
from awgbot.agent.reserve.journal.tail import C9_WAIT_REFUSED, OWN_TAIL_REFUSED
from awgbot.agent.reserve.move.away import AWAY_REFUSED, HOSTING_REFUSED
from awgbot.bot import errors, texts
from awgbot.bot.agent.refusal import tag
from awgbot.bot.screens import backups as bscreen
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import backups as words
from awgbot.bot.texts.settings.backup import restore_not_launched
from awgbot.domain.notices import fleet as notes
from awgbot.domain.services import agentports_backups
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

PREPARE = "backups.restore_prepare"
VER = "4.0.1"
PEER = "Резерв «Б» <2>"


def _said(op: str, data: dict) -> str:
    got = refusals.said("failed", data, op)
    assert got is not None and not got.markup, (op, data)
    return got.text


# прежние слова отказа перехода на выпуск копии — как их бросал план выпуска
_RELEASE = [
    notes.restore_not_release(VER),
    notes.restore_no_release(VER),
    notes.restore_other_digest(VER),
    notes.restore_github_down(VER),
    notes.restore_fetch_failed(VER),
    notes.restore_meta_bad(VER),
    notes.restore_up_requires(VER, "4.0.0"),
    notes.restore_other_generation(VER, 2, 1),
]


@pytest.mark.parametrize("former", _RELEASE)
def test_a_release_refusal_reads_as_the_words_the_release_plan_said(former):
    code, extra = agentports_backups.release_why(former, VER)          # тот же разбор, что у подготовки
    data = {"why": code, "version": VER, **extra}
    assert _said(PREPARE, data) == former
    assert set(words.WORDS) >= {(PREPARE, code)}


def test_every_release_code_of_the_contract_has_words():
    release = {bm.NOT_RELEASE, bm.NO_RELEASE, bm.OTHER_DIGEST, bm.GITHUB_DOWN, bm.FETCH_FAILED, bm.META_BAD,
               bm.UP_REQUIRES, bm.OTHER_GENERATION}
    assert {why for op, why in words.WORDS if op == PREPARE} >= release | {bm.AWAY, bm.HOSTING, bm.WAITING,
                                                                            bm.INSTALL_BUSY}


@pytest.mark.parametrize("data, former", [
    ({"why": bm.AWAY, "peer": PEER}, AWAY_REFUSED.format(name=PEER)),
    ({"why": bm.HOSTING, "peer": PEER}, HOSTING_REFUSED.format(name=PEER)),
    ({"why": bm.WAITING, "wait": "tail", "peer": PEER}, OWN_TAIL_REFUSED.format(name=PEER, what="восстановление")),
    ({"why": bm.WAITING, "wait": "journal", "peer": PEER}, C9_WAIT_REFUSED.format(name=PEER, what="восстановление")),
])
def test_the_pair_refusals_are_the_words_of_the_reserve(data, former):
    assert _said(PREPARE, data) == former


def test_the_action_word_of_the_wait_is_the_one_of_the_former_path():
    assert words.WHAT == agentports_backups._RESTORE_WHAT


def test_the_install_lock_reads_as_the_former_line():
    assert _said(PREPARE, {"why": bm.INSTALL_BUSY}) == texts.RESTORE_INSTALL_BUSY


def test_a_refused_launch_is_the_answer_of_the_host_service_as_is():
    assert _said("backups.restore_start", {"why": bm.LAUNCH, "detail": "unit <x> & y"}) == "unit <x> & y"


@pytest.mark.parametrize("reason", ["DUMMY", "a <b> & c", ""])
def test_the_not_launched_line_is_the_former_one(reason):
    assert restore_not_launched(reason) == notes.restore_not_launched(reason)


def test_through_the_agent_client_the_line_is_the_same_as_the_former_path():
    e = ApiError("failed", {"why": bm.GITHUB_DOWN, "version": VER})
    tag(e, PREPARE)
    assert errors.spoken(e)
    assert restore_not_launched(errors.error_text(e)) == notes.restore_not_launched(notes.restore_github_down(VER))


def test_the_phrase_limit_of_the_bot_is_the_one_of_the_module():
    assert bscreen.PHRASE_MIN == bm.PHRASE_MIN == _crypto.MIN_PASSPHRASE_LEN
