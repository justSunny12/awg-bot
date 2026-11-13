"""Слова отказов осмотра присланной копии и письма с копией у бота — те же байты, что у прежнего пути.

Прежний путь говорил «⚠️ Файл не принят: …» словами тела осмотра (его константы), правила приёма
копии (`domain/backup/meta.words` по исходу правила), шага схемы копии 4.x (`meta.step_words` по коду и
словам ядра), плана выпуска и резерва. Договор несёт код и данные: на каждом исходе слова бота по данным
отказа, которые строит операция осмотра, совпадают с прежними; письмо с копией, не ушедшее, — словами
почты как есть («🔴 …» строкой, как у прежней кнопки). Таблица на образцах.

Цена ошибки: администратор присылает копию другой версии или чужую — и слышит «внутреннюю ошибку» или
иную причину, чем вчера, а команда терминала теряет моноширинный вид.
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups import _inspect, _spy
from awgbot.agent.backups import model as bm
from awgbot.agent.backups._accept import Verdict
from awgbot.agent.reserve.move.away import AWAY_REFUSED
from awgbot.bot import errors, texts
from awgbot.bot.agent.refusal import tag
from awgbot.bot.handlers import restoreask
from awgbot.bot.texts import refusals
from awgbot.common import compat
from awgbot.domain.backup import meta
from awgbot.domain.notices import fleet as notes
from awgbot.domain.services import agentports_backups
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

INSPECT = "backups.inspect"
VER = "4.0.1"


def _said(op: str, data: dict) -> str:
    got = refusals.said("failed", data, op)
    assert got is not None and not got.markup, (op, data)
    return got.text


@pytest.mark.parametrize("code, former", [
    (bm.OPEN, _inspect.OPEN_REFUSAL), (bm.NOT_BACKUP, _inspect.NOT_BACKUP), (bm.RANDOM_KEY, _inspect.RANDOM_KEY),
    (bm.NO_PHRASE, _inspect.NO_PHRASE_HERE), (bm.WRONG_PHRASE, _inspect.WRONG_PHRASE),
    (bm.DB_UNREADABLE, _inspect.UNREADABLE),
])
def test_the_refusals_of_the_body_read_as_its_own_words(code, former):
    assert _spy._WORDS[former] == code                   # тот же код, что операция ставит этим словам
    assert _said(INSPECT, {"why": code}) == former


@pytest.mark.parametrize("verdict", [
    Verdict(why=bm.NOT_BACKUP), Verdict(why=bm.GW_COPY), Verdict(why=bm.COPY_GENERATION),
    Verdict(why=bm.OTHER_ADMIN, version="4.0.0"), Verdict(why=bm.BUILD_COPY, version="4.1.0"),
    Verdict(why=bm.TOO_OLD), Verdict(why=bm.TOO_OLD, version="3.4.0"),
    Verdict(why=bm.TOO_OLD, version="4.0.1", floor="4.0.2"), Verdict(why=bm.TOO_OLD, floor="4.0.2"),
    Verdict(why=bm.SCHEMA_NEWER), Verdict(why=bm.SCHEMA_NEWER, version="4.9.1"),
    Verdict(why=bm.SCHEMA_OLDER), Verdict(why=bm.SCHEMA_OLDER, version="4.0.0"),
])
def test_the_rule_of_acceptance_reads_as_its_former_words(verdict, monkeypatch, st_refusal):
    data = st_refusal(verdict)
    assert _said(INSPECT, data) == meta.words(verdict)
    monkeypatch.setattr(compat, "COMPAT_FLOOR", "9.9.9")   # линия совместимости читается в момент отказа
    assert _said(INSPECT, data) == meta.words(verdict)


@pytest.fixture()
def st_refusal(tmp_path):
    """Данные отказа так, как их строит операция осмотра по исходу правила."""
    from tests.backupsstand import Stand
    st = Stand(tmp_path)

    def build(verdict: Verdict | None, step: tuple[str, str] | None = None) -> dict:
        return _spy._refusal(st.bk, _spy._Seen(verdict=verdict, step=step), "")
    yield build
    st.close()


@pytest.mark.parametrize("cause, detail", [
    ("state_unowned", "в базе есть ключи состояния без владельца: zz_DUMMY"),
    ("step_failed", "шаг 1 «state»: <DUMMY> & сбой"),
    ("step_failed", ""),
])
def test_a_failed_step_reads_as_the_kernel_words_of_the_former_path(cause, detail, st_refusal):
    data = st_refusal(None, step=(cause, detail))
    assert data["why"] == bm.STEP_FAILED
    assert _said(INSPECT, data) == meta.step_words(cause, detail)


_RELEASE = [
    notes.restore_not_release(VER), notes.restore_no_release(VER), notes.restore_other_digest(VER),
    notes.restore_github_down(VER), notes.restore_meta_bad(VER), notes.restore_up_requires(VER, "4.0.0"),
    notes.restore_other_generation(VER, 2, 1),
]


@pytest.mark.parametrize("former", _RELEASE)
def test_a_release_refusal_of_the_inspection_reads_as_the_release_plan(former):
    code, extra = agentports_backups.release_why(former, VER)
    assert _said(INSPECT, {"why": code, "version": VER, **extra}) == former


def test_the_pair_refusal_of_the_inspection_is_the_words_of_the_reserve():
    assert _said(INSPECT, {"why": bm.AWAY, "peer": "Б"}) == AWAY_REFUSED.format(name="Б")


def test_every_refusal_code_of_the_inspection_has_words():
    codes = {bm.OPEN, bm.NOT_BACKUP, bm.RANDOM_KEY, bm.NO_PHRASE, bm.WRONG_PHRASE, bm.GW_COPY, bm.TOO_OLD,
             bm.COPY_GENERATION, bm.OTHER_ADMIN, bm.BUILD_COPY, bm.SCHEMA_NEWER, bm.SCHEMA_OLDER, bm.DB_UNREADABLE,
             bm.STEP_FAILED, bm.NOT_RELEASE, bm.GITHUB_DOWN, bm.NO_RELEASE, bm.OTHER_DIGEST, bm.META_BAD,
             bm.OTHER_GENERATION, bm.UP_REQUIRES, bm.AWAY, bm.HOSTING, bm.WAITING}
    assert {why for op, why in refusals.WORDS if op == INSPECT} >= codes


def test_the_terminal_command_stays_monospaced_through_the_agent_client():
    e = ApiError("failed", {"why": bm.WRONG_PHRASE})
    tag(e, INSPECT)
    assert errors.spoken(e)
    line = texts.restore_rejected(errors.error_text(e))
    assert line == texts.restore_rejected(_inspect.WRONG_PHRASE)
    assert "<code>sudo awg-bot restore &lt;файл&gt;</code>" in line


@pytest.mark.parametrize("reason", ["SMTP 535 <bad> & co", ""])
def test_a_mail_not_sent_reads_as_the_mail_error_line_of_the_former_button(reason):
    from awgbot.infra.mail import MailError
    e = ApiError("failed", {"why": bm.MAIL, "detail": reason})
    tag(e, "backups.mail")
    assert errors.error_line(e, "🔴") == errors.error_line(MailError(reason), "🔴")


def test_the_file_name_limit_of_the_bot_is_the_one_of_the_contract():
    import typing
    limit = typing.get_args(bm.FileName)[1]
    assert restoreask.NAME_MAX == limit.n
