"""Копия кнопкой «💾 Сделать сейчас» операциями договора модуля копий: письмо с копией (`mail`) и доставка
в чат (`make_delivered`) на телах модуля; отказ шага схемы копии 4.x несёт слова ядра; отпечаток
присланного файла — одна функция модуля.

- письмо: только файлы копий каталога копий, подпись и письмо — портом прежней кнопки; ушло — ящик в
  ответ и отметка события, поставленная не позже снятия копии, закрыта; отказ почты — `failed{mail}` с её
  словами, отметка остаётся;
- доставка в чат закрывает отметку события копией, снятой не раньше неё, а месяц месячной копии — нет;
- гостевой экземпляр копий не ведёт — отказ до порта.

Цена ошибки: письмо по имени с путём — любой файл хоста уходит вложением; отметка, закрытая при
неушедшем письме, — копии по событию не будет, а у человека её нет; закрытый кнопкой месяц — месячная
копия пропала молча; отказ шага без слов — «базу резервной копии не перевести: step_failed» вместо
причины.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest

from awgbot.agent.backups import _events, _flows, _spy
from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups import model as bm
from awgbot.proto.codec import MethodCodec
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from tests.backupsstand import Account, Stand

pytestmark = pytest.mark.unit

PHRASE = "DUMMY-phrase-of-the-copies"
OPS = ops_of(backups_api.Api, "backups")


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path)
    s.bk.phrase_set(PHRASE)
    s.w.account = Account()
    yield s
    s.close()


def _why(call) -> dict:
    with pytest.raises(ApiError) as e:
        call()
    assert e.value.name == "failed", e.value
    return dict(e.value.data)


def _ported(st: Stand) -> list[tuple]:
    return [c for c in st.w.calls if c[0] in ("mail_now", "event_covered")]


# ── письмо с копией ──────────────────────────────────────────────────────────

def test_a_mailed_copy_answers_the_box_and_closes_the_earlier_event(st):
    st.bk.event_mark("host")
    st.at += timedelta(minutes=1)
    made = st.bk.make()
    got = st.bk.mail(made.made_at, made.names)
    mc = MethodCodec(OPS["mail"], owner="backups")
    assert mc.decode_result(mc.encode_result(got)) == got == "box@example.org"
    assert _ported(st) == [("mail_now", made.names), ("event_covered", made.made_at)]
    assert st.key(_events.EVENT_KEY) == ""


def test_a_copy_made_before_the_event_leaves_the_event_mark(st):
    made = st.bk.make()
    st.at += timedelta(minutes=1)
    st.bk.event_mark("host")
    st.bk.mail(made.made_at, made.names)
    assert st.key(_events.EVENT_KEY), "копия, снятая до события, закрыла его отметку"


def test_a_refused_mail_says_the_mail_words_and_keeps_the_event_mark(st):
    st.bk.event_mark("host")
    st.at += timedelta(minutes=1)
    made = st.bk.make()
    st.w.mail_said = "SMTP 535 <DUMMY>" + "x" * 2000
    data = _why(lambda: st.bk.mail(made.made_at, made.names))
    assert data == {"why": bm.MAIL, "detail": st.w.mail_said[:1000]}
    assert _ported(st) == [("mail_now", made.names)]
    assert st.key(_events.EVENT_KEY), "письмо не ушло, а отметка события закрыта"


@pytest.mark.parametrize("name", ["../state.db", "/etc/awg-bot-backup-main-1.tgz.enc", "notes.txt",
                                  "awg-bot-backup-main-missing.tgz.enc", ".awg-bot-backup-main-1.tgz.enc"])
def test_only_copies_of_the_folder_are_mailed(st, name):
    made = st.bk.make()
    (st.root / "backups" / ".awg-bot-backup-main-1.tgz.enc").write_bytes(b"DUMMY")
    assert _why(lambda: st.bk.mail(made.made_at, [made.names[0], name])) == {"why": bm.NO_FILE}
    assert _ported(st) == [], "письмо ушло при чужом имени в перечне"


def test_the_box_switched_off_right_after_the_mail_answers_empty(st):
    made = st.bk.make()

    def gone(paths):
        st.w.account = None
        return ""
    st.ports.hooks.mail_now = gone
    assert st.bk.mail(made.made_at, made.names) == ""


def test_the_guest_instance_neither_mails_nor_closes_the_event(st):
    made = st.bk.make()
    st.w.guest = True
    assert _why(lambda: st.bk.mail(made.made_at, made.names)) == {"why": bm.GUEST}
    assert _why(lambda: st.bk.make_delivered(made.made_at)) == {"why": bm.GUEST}
    assert _ported(st) == []


# ── доставка в чат ───────────────────────────────────────────────────────────

def test_a_delivered_copy_closes_the_event_but_not_the_month(st):
    st.bk.month_done("2026-10")
    st.at += timedelta(days=30)
    [monthly] = st.bk.monthly(False)
    assert monthly.kind == "made"
    st.bk.event_mark("host")
    st.at += timedelta(minutes=1)
    made = st.bk.make()
    assert st.bk.make_delivered(made.made_at) is None
    assert st.key(_events.EVENT_KEY) == "" and st.key(_events.MONTH_KEY) == "2026-10"
    assert st.bk.live.monthly is not None and st.bk.live.monthly.made_at == monthly.copy.made_at


def test_a_delivery_of_a_copy_made_before_the_event_keeps_it(st):
    made = st.bk.make()
    st.at += timedelta(minutes=1)
    st.bk.event_mark("host")
    st.bk.make_delivered(made.made_at)
    assert st.key(_events.EVENT_KEY)


# ── отказ шага схемы и отпечаток ─────────────────────────────────────────────

def test_a_failed_step_carries_the_kernel_words_within_the_limit(st):
    seen = _spy._Seen(step=("step_failed", "DUMMY kernel words " + "y" * 2000))
    got = _spy._refusal(st.bk, seen, "DUMMY")
    assert got["why"] == bm.STEP_FAILED and got["cause"] == "step_failed"
    assert got["detail"] == seen.step[1][:_spy.DETAIL_MAX] and len(got["detail"]) == 1000


def test_the_fingerprint_is_the_head_of_sha256():
    raw = b"DUMMY-copy"
    assert _flows.fingerprint(raw) == hashlib.sha256(raw).hexdigest()[:12]
