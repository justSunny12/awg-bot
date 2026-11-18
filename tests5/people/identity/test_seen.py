"""Отметка «написал этому адаптеру» (`seen`), сверка имён аккаунтов (`label_refresh`, `stale`).

Цена ошибки: очередь событий считает диалог открытым с ботом, которому человек не писал, — сообщения уходят
в пустоту; смена бота стирает отметки, и все сообщения встают ждать; один человек отмечает чужой аккаунт;
каждое сообщение в чате — запись в базу; суточная сверка имён ходит в Telegram по одним и тем же аккаунтам.
"""
from __future__ import annotations

import pytest

from awgbot.agent.identity.model import SEEN_REFRESH_S
from awgbot.proto.errors import ApiError

from ._make import tg, why

BOT_A = "telegram:4242"
BOT_B = "telegram:4343"


def _binding(w, subject: str):
    who = w.api.of_binding("telegram", subject)
    assert who is not None
    return next(b for b in who.bindings if (b.provider, b.subject) == ("telegram", subject))


def _seen(w, actor, subject, adapter=BOT_A, label="Проба", handle="proba"):
    w.st.act_as(actor)
    try:
        return w.api.seen("telegram", subject, label, handle, adapter)
    finally:
        w.st.act_as(None)


@pytest.fixture
def admin(w):
    w.appoint([tg(1, "Проба", "proba"), tg(2)])
    return w


def test_an_empty_mark_means_the_account_wrote_to_no_bot(admin):
    b = _binding(admin, "1")
    assert (b.seen_by, b.seen_at) == (None, None), "назначенному без сообщения боту поставлена отметка «написал»"


def test_the_adapter_marks_any_account(admin):
    assert _seen(admin, "adapter:telegram", "1") is True
    b = _binding(admin, "1")
    assert (b.seen_by, b.seen_at) == (BOT_A, admin.st.clock.moment())


def test_a_person_marks_his_own_account(admin):
    assert _seen(admin, "telegram:2", "2", label="Новое имя", handle="new") is True
    b = _binding(admin, "2")
    assert (b.seen_by, b.label, b.handle) == (BOT_A, "Новое имя", "new"), "имя аккаунта не обновлено отметкой"


def test_a_person_is_refused_marking_another_account(admin):
    before = _binding(admin, "1")
    with pytest.raises(ApiError) as e:
        _seen(admin, "telegram:2", "1")
    assert why(e) == ("denied", "owner")
    assert _binding(admin, "1") == before


def test_no_binding_is_false(admin):
    assert _seen(admin, "adapter:telegram", "999") is False
    assert admin.api.of_binding("telegram", "999") is None, "отметка завела привязку"


def test_the_same_mark_is_not_rewritten_within_a_day(admin):
    """Каждое сообщение — не запись: та же отметка в пределах суток момента не двигает."""
    _seen(admin, "adapter:telegram", "1")
    first = _binding(admin, "1").seen_at
    admin.st.clock.shift(hours=1)
    assert _seen(admin, "adapter:telegram", "1") is True
    assert _binding(admin, "1").seen_at == first, "та же отметка переписана раньше суток"
    admin.st.clock.shift(seconds=SEEN_REFRESH_S)
    _seen(admin, "adapter:telegram", "1")
    assert _binding(admin, "1").seen_at == admin.st.clock.moment(), "отметка старше суток не обновлена"


@pytest.mark.parametrize("change", ["label", "adapter"])
def test_a_changed_mark_is_written_at_once(admin, change):
    _seen(admin, "adapter:telegram", "1")
    admin.st.clock.shift(minutes=5)
    if change == "label":
        _seen(admin, "adapter:telegram", "1", label="Другое")
        assert _binding(admin, "1").label == "Другое"
    else:
        _seen(admin, "adapter:telegram", "1", adapter=BOT_B)
        assert _binding(admin, "1").seen_by == BOT_B
    assert _binding(admin, "1").seen_at == admin.st.clock.moment()


def test_a_new_bot_does_not_erase_the_marks_for_the_old_one(admin):
    """Смена бота отметок не стирает: прежние просто не о нём — читатель сравнивает с нынешним адаптером."""
    _seen(admin, "adapter:telegram", "1", adapter=BOT_A)
    _seen(admin, "adapter:telegram", "2", adapter=BOT_B)
    assert (_binding(admin, "1").seen_by, _binding(admin, "2").seen_by) == (BOT_A, BOT_B)


# ── сверка имён ──────────────────────────────────────────────────────────────

def test_label_refresh_renames_and_leaves_the_mark(admin):
    _seen(admin, "adapter:telegram", "1")
    admin.st.act_as("adapter:telegram")
    assert admin.api.label_refresh("telegram", "1", "Сверено", "checked") is True
    assert admin.api.label_refresh("telegram", "999", "Нет", "") is False
    admin.st.act_as(None)
    b = _binding(admin, "1")
    assert (b.label, b.handle, b.seen_by) == ("Сверено", "checked", BOT_A), "сверка имени тронула отметку «написал»"


def test_stale_lists_unchecked_accounts_and_drops_the_checked_ones(admin):
    now = admin.st.clock.moment()
    assert {r.subject for r in admin.api.stale("telegram", now)} == {"1", "2"}
    admin.api.label_refresh("telegram", "1", "Проба", "proba")
    assert [r.subject for r in admin.api.stale("telegram", now)] == ["2"], "сверенное сейчас снова в перечне"
    admin.st.clock.shift(days=2)
    admin.api.label_refresh("telegram", "2", "", "")
    later = admin.st.clock.clock.moment()
    assert [r.subject for r in admin.api.stale("telegram", later)] == ["1"]
    assert len(admin.api.stale("telegram", admin.st.clock.clock.after(1), 1)) == 1, "предел перечня не соблюдён"


def test_stale_is_by_provider(admin):
    later = admin.st.clock.clock.after(1)
    assert all(r.provider == "cli" for r in admin.api.stale("cli", later)), "в перечне терминала — аккаунты Telegram"


def test_stale_puts_the_oldest_first(admin):
    admin.api.label_refresh("telegram", "2", "", "")
    admin.st.clock.shift(hours=1)
    admin.api.label_refresh("telegram", "1", "", "")
    admin.st.clock.shift(hours=1)
    assert [r.subject for r in admin.api.stale("telegram", admin.st.clock.moment())] == ["2", "1"]


def test_seen_counts_as_a_check_of_the_name(admin):
    """Сообщение несёт имя, как его называет поставщик сейчас: отмеченная привязка из сверки выпадает."""
    _seen(admin, "adapter:telegram", "1")
    now = admin.st.clock.moment()
    assert [r.subject for r in admin.api.stale("telegram", now)] == ["2"]


def test_label_refresh_of_an_account_that_never_wrote_leaves_it_unmarked(admin):
    """Сверка имени — не «написал»: аккаунт, не писавший боту, после сверки так и не писал."""
    admin.st.act_as("adapter:telegram")
    admin.api.label_refresh("telegram", "2", "Сверено", "")
    admin.st.act_as(None)
    b = _binding(admin, "2")
    assert (b.seen_by, b.seen_at, b.label) == (None, admin.st.clock.moment(), "Сверено")


# ── принятый код — «написал» ─────────────────────────────────────────────────

def _claim(w, code, subject, adapter=BOT_A, label=""):
    w.st.act_as(f"telegram:{subject}")
    try:
        return w.api.claim(code, label, "", adapter)
    finally:
        w.st.act_as(None)


def test_a_claimed_invite_marks_the_new_binding_as_written_to_the_bot(w):
    """Человек только что прислал код боту: диалог открыт — иначе всё, что ему адресовано, ждало бы."""
    _claim(w, w.api.code_issue("profile", 7).code, 500, label="Проба")
    b = _binding(w, "500")
    assert (b.seen_by, b.seen_at, b.label) == (BOT_A, w.st.clock.moment(), "Проба")


def test_a_claimed_code_marks_an_existing_binding_and_keeps_its_name(w):
    _claim(w, w.api.code_issue("profile", 7).code, 500, label="Проба")
    w.st.clock.shift(hours=2)
    _claim(w, w.api.code_issue("holder", 40).code, 500, adapter=BOT_B)
    b = _binding(w, "500")
    assert (b.seen_by, b.seen_at, b.label) == (BOT_B, w.st.clock.moment(), "Проба")


def test_a_claimed_admin_code_marks_the_admin_account(w):
    _claim(w, w.api.admin_code("first").code, 500)
    assert _binding(w, "500").seen_by == BOT_A


def test_a_claim_without_an_adapter_leaves_no_mark(w):
    w.claim(w.api.code_issue("profile", 7).code, 500)
    assert _binding(w, "500").seen_by is None


def test_a_refused_claim_leaves_no_mark(w):
    """Отказ достройщика откатывает предъявление целиком — и отметку тоже."""
    _claim(w, w.api.code_issue("profile", 7).code, 500)
    w.st.clock.shift(hours=2)
    before = _binding(w, "500")
    w.ports.holder.reset().refuse("failed", {"why": "target_gone"})
    with pytest.raises(ApiError):
        _claim(w, w.api.code_issue("holder", 40).code, 500, adapter=BOT_B)
    assert _binding(w, "500") == before
