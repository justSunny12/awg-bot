"""Тексты хвоста старой эпохи (domain/notices/reserve_tail.py): строки сводного
уведомления по записи спорного (чьё заменено и чьё осталось), заголовок с двумя
числами, «… и ещё N», Т-Ж5 четырёх вариантов, Т-Ж6.

Строка собирается из записи отчёта перебазирования (rsvjrn.rebase) — поля по
схеме, значения по смыслу колонки: даты — годом двумя цифрами, флаги —
«вкл/выкл», байты — объёмом, 0 — «без ограничения», статусы — словами; ключи и
коды — без значений.

Цена ошибки: имя колонки или сырое значение в чате — админ не понимает, что
потерялось; значение ключа или кода в тексте — секрет в истории Telegram;
«здесь» и «на «Beta»» наоборот — админ правит не на той стороне; «и ещё N»
неверным числом — правки теряются из виду; точка в конце уведомления —
против правила проекта.
"""
from __future__ import annotations

import pytest

from awgbot.domain.notices import reserve_tail as rn


def line(d: dict, *, profile: str = "Иван", device: str = "", taken: str = "", variant: str = "crash") -> str:
    return rn.tail_line(d, profile, device, taken, "Beta", variant)


def col(table: str, c: str, tail, kept) -> dict:
    return {"kind": "column", "table": table, "col": c, "tail": tail, "kept": kept}


# ── строки по колонкам ──────────────────────────────────────────────────────

def test_a_name_dispute_names_both_values_and_where_the_kept_one_is():
    assert line(col("clients", "name", "Маша", "Мария К.")) == \
        "профиль Иван, имя: «Маша» здесь заменено более поздним «Мария К.» на «Beta»"


def test_in_c9_the_kept_value_is_here():
    assert line(col("clients", "name", "Маша", "Мария К."), variant="c9") == \
        "профиль Иван, имя: «Маша» на «Beta» заменено более поздним «Мария К.» здесь"


def test_a_date_goes_with_a_two_digit_year():
    got = line(col("client_subscription", "period_end", "2026-11-15T00:00:00+03:00", "2026-11-01T00:00:00+03:00"))
    assert got == "профиль Иван, срок до: 15.11.26 здесь заменено более поздним 01.11.26 на «Beta»", got


@pytest.mark.parametrize("zone", ["America/New_York", "Europe/London", "Asia/Yekaterinburg"])
def test_a_bare_date_is_the_same_day_in_any_display_zone(monkeypatch, zone):
    """Чистая дата «2026-11-15» — тот же день в любом поясе показа: прочитанная
    полночью +03, западнее UTC+3 она стала бы 14.11 — срок в споре на день
    раньше, чем у профиля. Момент со временем — по-прежнему в поясе показа."""
    from zoneinfo import ZoneInfo
    from awgbot.util import timeutil
    monkeypatch.setattr(timeutil, "TZ", ZoneInfo(zone))
    got = line(col("client_subscription", "period_end", "2026-11-15", "2026-11-01"))
    assert got == "профиль Иван, срок до: 15.11.26 здесь заменено более поздним 01.11.26 на «Beta»", got
    west = zone != "Asia/Yekaterinburg"                 # 01:00 +03 западнее UTC+3 — ещё 14.11
    assert rn._date_yy("2026-11-15T01:00:00+03:00") == ("14.11.26" if west else "15.11.26")


@pytest.mark.parametrize("table, c, tail, kept, want", [
    ("clients", "routing_allowed", 1, 0, "РФ-доступ: вкл здесь заменено более поздним выкл на «Beta»"),
    ("device_traffic", "traffic_limit", 5 * 1024 ** 3, 0,
     "лимит трафика: 5 ГБ здесь заменено более поздним без ограничения на «Beta»"),
    ("client_quota", "bonus_bytes", 0, 5 * 1024 ** 3, "бонус: без ограничения здесь заменено более поздним 5 ГБ на «Beta»"),
    ("clients", "activation_status", "active", "pending", "вход: выполнен здесь заменено более поздним не выполнен на «Beta»"),
    ("client_subscription", "status", "expired", "active", "подписка: истекла здесь заменено более поздним активна на «Beta»"),
    ("clients", "device_limit", 5, 3, "устройств не больше: 5 здесь заменено более поздним 3 на «Beta»"),
])
def test_values_are_shown_by_their_meaning(table, c, tail, kept, want):
    got = line(col(table, c, tail, kept))
    assert got == f"профиль Иван, {want}", got


def test_an_unknown_column_is_a_general_line_without_values():
    got = line(col("clients", "kind", "owner-x", "owner-y"))
    assert "owner" not in got and "kind" not in got, got
    assert got == "профиль Иван: изменение здесь заменено более поздним на «Beta»", got


def test_a_mask_dispute_has_no_bits():
    got = line(col("clients", "block_reason", 3, 5))
    assert got == "профиль Иван: блокировка здесь заменена более поздней на «Beta»", got


@pytest.mark.parametrize("c", ["private_key", "preshared_key", "public_key"])
def test_keys_are_named_without_values_and_ask_for_a_new_config(c):
    d = {"kind": "column", "table": "devices", "col": c, "tail": "DUMMY-tail", "kept": "DUMMY-kept", "secret": True}
    got = line(d, device="iPad")
    assert "DUMMY" not in got, got
    assert got == "устройство «iPad» профиля Иван: ключи здесь заменены более поздними на «Beta». " \
                  "Выдай конфигурацию заново", got


def test_a_code_is_named_without_its_value():
    """Код той же цели выпустили обе стороны: спор по уникальности цели кода, значений нет."""
    d = {"kind": "unique", "table": "claims", "col": "target_id", "tail": None, "kept": None, "secret": True,
         "key": {"code_sha256": None}}
    assert line(d) == "профиль Иван: код поменяли и там, и здесь — на «Beta» остался свой"
    d = {"kind": "column", "table": "claims", "col": "expires_at", "tail": None, "kept": None, "secret": True}
    assert line(d) == "профиль Иван: код здесь заменён более поздним на «Beta»"


@pytest.mark.parametrize("table, c", [("identities", "subject"), ("clients", "participant_id")])
def test_a_taken_telegram_account_is_named_by_either_carrier(table, c):
    d = {"kind": "unique", "table": table, "col": c, "tail": {}, "kept": None}
    assert line(d) == "профиль Иван: изменения не применены — этот Telegram-аккаунт уже у другого профиля"


def test_an_account_changed_on_both_sides_is_named_without_participant_numbers():
    d = {"kind": "column", "table": "clients", "col": "participant_id", "tail": 7, "kept": 8}
    got = line(d)
    assert got == "профиль Иван: Telegram-аккаунт здесь заменён более поздним на «Beta»", got


# ── строки по виду спорного ─────────────────────────────────────────────────

def test_an_address_taken_names_who_took_it_and_asks_for_a_new_config():
    d = {"kind": "unique", "table": "devices", "col": "address"}
    got = line(d, profile="Олег", device="iPad", taken="«Pixel» профиля Анна")
    assert got == "устройство «iPad» профиля Олег — его адрес занял «Pixel» профиля Анна, заведённый на «Beta». " \
                  "Выдай «iPad» конфигурацию заново", got


def test_an_address_taken_in_c9_was_made_here():
    d = {"kind": "unique", "table": "devices", "col": "address"}
    assert "заведённый здесь" in line(d, profile="Олег", device="iPad", taken="«Pixel»", variant="c9")


def test_a_disputed_device_removal_asks_for_a_new_config():
    """Откат удаления вернул устройство без закрытого ключа — конфигурацию выдать заново."""
    got = line({"kind": "delete", "table": "devices", "col": "name"}, device="Ноутбук")
    assert got == "устройство «Ноутбук» профиля Иван: удаление здесь заменено более поздним изменением на «Beta». " \
                  "Выдай конфигурацию заново", got


def test_a_gone_row_says_the_record_is_no_more_there():
    assert line({"kind": "gone", "table": "clients"}) == \
        "профиль Иван: изменение не перенесено — на «Beta» этой записи уже нет"


def test_a_device_without_an_owner_is_not_signed_by_its_own_name():
    got = line(col("devices", "name", "A", "B"), profile="", device="iPad")
    assert got.startswith("устройство «iPad», ") and "профиля" not in got, got


# ── заголовок, «и ещё N» ────────────────────────────────────────────────────

@pytest.mark.parametrize("moved, n, head", [
    (3, 1, "ℹ️ Изменения, сделанные здесь перед переездом на «Beta»: перенесено — 3, заменено более поздними решениями — 1"),
    (0, 21, "ℹ️ Изменения, сделанные здесь перед переездом на «Beta»: заменено более поздними решениями — 21"),
])
def test_the_head_names_both_numbers_without_zeros(moved, n, head):
    text = rn.tail_replaced("crash", "Beta", moved, ["x"] * min(n, 5), n)
    assert text.startswith(head + "\n• x"), text


def test_the_c9_head():
    text = rn.tail_replaced("c9", "Beta", 4, ["x", "y"], 2)
    assert text.startswith("ℹ️ Изменения от гостевого экземпляра на «Beta» после потери связи: перенесено — 4, "
                           "заменено более поздними решениями — 2\n• x\n• y"), text


def test_twelve_disputes_show_five_lines_and_seven_more():
    lines = [f"профиль П{n}: правка" for n in range(12)]
    text = rn.tail_replaced("crash", "Beta", 0, lines, 12)
    assert text.count("\n• ") == 5 and text.endswith("\n… и ещё 7"), text
    assert "П5" not in text, "шестая строка в тексте"


def test_five_disputes_have_no_more():
    text = rn.tail_replaced("crash", "Beta", 0, ["a"] * 5, 5)
    assert "и ещё" not in text and text.count("\n• ") == 5


# ── Т-Ж5, Т-Ж6 ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("variant, want", [
    ("crash", "ℹ️ Изменения, сделанные здесь перед переездом на «Beta», перенесены туда: 4"),
    ("c9", "ℹ️ Изменения от гостевого экземпляра на «Beta» после потери связи перенесены сюда: 12"),
    ("self", "ℹ️ Изменения, сделанные здесь перед переездом на «Beta», перенесены после возврата: 4"),
    ("rearm", "ℹ️ Изменения гостевого экземпляра на «Beta», сделанные до возврата ему права записи, перенесены: 4"),
])
def test_tj5_variants(variant, want):
    assert rn.tail_moved(variant, "Beta", 12 if variant == "c9" else 4) == want


def test_tj6_texts_and_no_final_period():
    stalled = rn.follow_stalled("Beta", "здесь — по 14:02")
    assert stalled == "⚠️ Данные здесь перестали догонять гостевой экземпляр на «Beta»: здесь — по 14:02"
    ok = rn.follow_ok("Beta")
    assert ok == "🟢 Данные здесь снова следуют за гостевым экземпляром на «Beta»"
    for t in (stalled, ok, rn.tail_moved("crash", "Beta", 1), rn.tail_replaced("crash", "Beta", 1, ["a"], 1)):
        assert not t.rstrip().endswith("."), t


# ── «не применено / не применены» по форме числа ────────────────────────────
# Глагол согласуется с числом так же, как существительное: «21 изменение не
# применены» — безграмотная строка в уведомлении, которое админ должен прочитать
# и поверить.

@pytest.mark.parametrize("n, noun, verb", [
    (1, "1 изменение", "не применено"), (2, "2 изменения", "не применены"), (5, "5 изменений", "не применены"),
    (21, "21 изменение", "не применено"), (22, "22 изменения", "не применены"), (11, "11 изменений", "не применены"),
])
def test_lost_edits_agree_with_the_number(n, noun, verb):
    text = rn.jrn_lost("Beta", 100, 100 + n - 1)
    assert text.startswith(f"⚠️ {noun} от гостевого экземпляра на «Beta» {verb} — профили и устройства"), text
    assert text.endswith("проверь глазами"), f"уведомление с точкой или без совета: {text!r}"


@pytest.mark.parametrize("n, noun, verb", [
    (1, "1 изменение", "не применено"), (2, "2 изменения", "не применены"), (5, "5 изменений", "не применены"),
    (21, "21 изменение", "не применено"), (22, "22 изменения", "не применены"), (11, "11 изменений", "не применены"),
])
def test_my_lost_decisions_agree_with_the_number(n, noun, verb):
    text = rn.jrn_mine_lost("Beta", 7, 7 + n - 1)
    assert text.startswith(f"⚠️ {noun} перед переездом {verb} на «Beta» (журнал на резерве прочитан не целиком)"), text
    assert text.endswith("— правки резерва легли поверх, проверь глазами"), \
        f"чьи правки легли поверх — не сказано или точка в конце: {text!r}"


# ── журнал второй стороны не пишется: совет по причине ──────────────────────

def test_a_full_disk_asks_to_free_space():
    text = rn.keep_write_failed("Alpha", "[Errno 28] No space left on device", no_space=True)
    assert "освободи место на диске, запись возобновится сама" in text and "проверь" not in text, text
    assert "— данные для переезда не обновляются;" in text, f"чьи данные — висячее «его»: {text!r}"
    assert not text.endswith("."), text


def test_another_disk_error_asks_to_check_the_disk_not_to_free_space():
    """EIO, EROFS: место есть — совет «освободи место» уводит админа чистить диск,
    пока тот сыплется."""
    text = rn.keep_write_failed("Alpha", "[Errno 5] Input/output error", no_space=False)
    assert "проверь диск, запись возобновится сама" in text and "место на диске" not in text, text
    assert "— данные для переезда не обновляются;" in text, f"чьи данные — висячее «его»: {text!r}"
    assert rn.keep_write_failed("Alpha", "x") == rn.keep_write_failed("Alpha", "x", no_space=False), \
        "по умолчанию — не «нет места»"


# ── отказ С9 во всплывашке ──────────────────────────────────────────────────

def _utf16(s: str) -> int:
    """Длина так, как её считает Telegram (единицы UTF-16), а не знаки Python."""
    return len(s.encode("utf-16-le")) // 2


def test_the_c9_refusal_with_a_long_pair_name_keeps_its_advice_within_a_toast():
    """Отказ «⬆️ Обновить» идёт всплывашкой `str(e)[:200]` (handlers/fleet.py), а
    Telegram меряет 200 в единицах UTF-16: с именем пары в 60 знаков совет «отмени
    ожидание» обязан уцелеть целиком — иначе администратор, чей резерв не вернётся,
    не узнаёт, как выйти из ожидания."""
    from awgbot.domain.services.reserve.journal.tail import C9_WAIT_REFUSED
    full = C9_WAIT_REFUSED.format(name="Ж" * 60, what="обновление")
    assert _utf16(full) <= 200, f"всплывашка С9 длиннее 200 единиц UTF-16: {_utf16(full)}"
    toast = full[:200]
    assert toast == full and toast.endswith("(либо отмени ожидание)"), toast
    assert toast.count("Ж" * 60) == 1, "имя пары в отказе дважды — съедает место совета"


def test_the_own_tail_refusal_with_a_long_pair_name_fits_a_toast():
    """Отказ своего хвоста — та же всплывашка: с именем в 60 знаков — целиком, со
    сроком «после завершения» в конце."""
    from awgbot.domain.services.reserve.journal.tail import OWN_TAIL_REFUSED
    full = OWN_TAIL_REFUSED.format(name="Ж" * 60, what="обновление")
    assert _utf16(full) <= 200, f"всплывашка своего хвоста длиннее 200 единиц UTF-16: {_utf16(full)}"
    assert full.endswith("обновление станет возможным после завершения"), full
