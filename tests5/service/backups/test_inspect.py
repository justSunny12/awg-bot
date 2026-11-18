"""Осмотр присланной копии (`inspect`): своя копия годится и откладывается под отпечатком, чужая, старая,
новее установленного, не той фразы и не копия вовсе — отказ названным кодом; пара мешает — до расшифровки.

Цена ошибки: копия, снятая на выпуске новее установленного, восстанавливается старым кодом (база новее кода);
копия 4.x принимается и ломает данные; копия чужого администратора из чата переписывает сервер; во время хода
резерва копию расшифровывают и раскладывают — пользователи второго сервера теряют данные; отложенная копия с
ключами живёт на диске дольше часа.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import ApiError

from ._make import OTHER_TG, PHRASE, RELEASE, held, participant, why


def copy_of(b) -> bytes:
    """Снятая на этом сервере копия — байтами (её пришлёт человек)."""
    made = b.api.make()
    assert len(made.names) == 1, "копия — не один файл"
    return b.copy_bytes(made.names[0])


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    return b


def test_an_own_copy_is_accepted_with_a_plan_of_the_same_line(ready):
    data = copy_of(ready)
    got = ready.api.inspect(ready.blob(data), "awg-backup.tar.gpg")
    assert len(got.fp) == 12 and all(c in "0123456789abcdef" for c in got.fp), "отпечаток — не 12 знаков hex"
    assert got.plan.line == "same", "своя копия — не «тот же сервер»"
    assert got.plan.version == RELEASE, "план не называет выпуск, на котором снята копия"
    assert got.plan.empty is True and got.plan.slots == [], "у сервера без шлюзов план несёт слоты"
    assert got.plan.replaced_profiles == got.plan.replaced_devices == 0
    assert ready.api.restore_ready(got.fp).file is True, "принятая копия не отложена под отпечатком"


def test_the_same_file_gives_the_same_fingerprint(ready):
    data = copy_of(ready)
    first = ready.api.inspect(ready.blob(data), "a").fp
    assert ready.api.inspect(ready.blob(data), "b").fp == first, "отпечаток зависит не от файла"


def test_a_new_inspection_replaces_the_deferred_copy(ready):
    """Отложенная копия — одна: прежняя уходит, её кнопка больше ничего не восстановит."""
    a = ready.api.inspect(ready.blob(copy_of(ready)), "a").fp
    ready.st.clock.shift(minutes=1)
    bb = ready.api.inspect(ready.blob(copy_of(ready)), "b").fp
    assert a != bb
    assert ready.api.restore_ready(a).file is False, "прежняя отложенная копия осталась"
    assert ready.api.restore_ready(bb).file is True


def test_the_deferred_copy_lives_one_hour(ready):
    fp = ready.api.inspect(ready.blob(copy_of(ready)), "a").fp
    ready.st.clock.shift(minutes=59)
    assert ready.api.restore_ready(fp).file is True, "отложенная копия ушла раньше часа"
    ready.st.clock.shift(minutes=2)
    assert ready.api.restore_ready(fp).file is False, "отложенная копия живёт дольше часа"


# ── отказы осмотра ───────────────────────────────────────────────────────────

def test_a_wrong_phrase_is_refused(ready):
    data = copy_of(ready)
    ready.phrase("DUMMY-not-that-phrase")
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(data), "a")
    assert why(e) == ("failed", "wrong_phrase")


def test_without_a_phrase_a_copy_is_not_opened(b, make):
    b.phrase(PHRASE)
    data = copy_of(b)
    fresh = make("fresh")
    with pytest.raises(ApiError) as e:
        fresh.api.inspect(fresh.blob(data), "a")
    assert why(e) == ("failed", "no_phrase")


@pytest.mark.parametrize("junk", [b"", b"DUMMY not a copy at all", bytes(range(256)) * 4])
def test_what_is_not_a_copy_is_refused_and_nothing_is_deferred(ready, junk):
    before = ready.files()
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(junk), "junk.bin")
    assert e.value.name == "failed" and e.value.data["why"] in {"open", "not_backup"}, \
        f"не копия — отказ {e.value.data!r}"
    assert ready.files() == before, "отвергнутый файл отложен на диске"


def test_a_copy_of_another_admin_from_the_chat_is_refused(ready):
    data = copy_of(ready)
    ready.w.admin = participant(2, OTHER_TG)
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(data), "a")
    assert why(e) == ("failed", "other_admin")


def test_a_copy_made_below_the_own_line_is_too_old(make):
    """Копии ниже своей линии (у 5.0.0 — копии 4.x) не принимаются: разбора прежней формы нет."""
    old = make("old", release="4.9.0")
    old.phrase(PHRASE)
    data = copy_of(old)
    new = make("new")
    new.phrase(PHRASE)
    new.w.admin = old.w.admin
    with pytest.raises(ApiError) as e:
        new.api.inspect(new.blob(data), "a")
    assert why(e) == ("failed", "too_old")
    assert e.value.data.get("version") == "4.9.0", "отказ не называет выпуск копии"


def test_a_copy_made_on_a_newer_release_is_refused_newer(make):
    """Восстановление выпуск не меняет: копию с выпуска новее — сначала обновиться до него."""
    future = make("future", release="5.0.3")
    future.phrase(PHRASE)
    data = copy_of(future)
    now = make("now", release="5.0.1")
    now.phrase(PHRASE)
    with pytest.raises(ApiError) as e:
        now.api.inspect(now.blob(data), "a")
    assert why(e) == ("failed", "newer")
    assert (e.value.data.get("version"), e.value.data.get("installed")) == ("5.0.3", "5.0.1"), \
        "отказ не называет обе версии"


def test_a_copy_of_an_older_release_of_the_line_is_accepted_on_the_installed_code(make):
    """Копия старшего выпуска 5.x восстанавливается установленным кодом: план называет выпуск копии."""
    past = make("past", release="5.0.0")
    past.phrase(PHRASE)
    data = copy_of(past)
    now = make("now", release="5.0.2")
    now.phrase(PHRASE)
    got = now.api.inspect(now.blob(data), "a")
    assert got.plan.version == "5.0.0", "план не говорит, на каком выпуске снята копия"
    assert now.api.restore_ready(got.fp).file is True


def test_the_same_release_is_not_newer(make):
    a = make("a", release="5.0.1")
    a.phrase(PHRASE)
    data = copy_of(a)
    assert a.api.inspect(a.blob(data), "a").plan.version == "5.0.1"


# ── пара мешает — до расшифровки ─────────────────────────────────────────────

@pytest.mark.parametrize("h", [held("away"), held("reserve_hosting"), held("reserve_waiting", wait="tail"),
                               held("reserve_busy", busy="taking")])
def test_the_pair_refuses_the_inspection_with_its_reason(ready, h):
    data = copy_of(ready)
    ready.w.held = h
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(data), "a")
    assert why(e) == ("failed", h.why)
    assert e.value.data.get("peer") == "Beta", "отказ пары не называет второй сервер"
    if h.busy:
        assert e.value.data.get("busy") == h.busy, "отказ хода резерва не называет ход"
    if h.wait:
        assert e.value.data.get("wait") == h.wait


def test_the_pair_refuses_before_decryption(ready):
    """Мусор при занятой паре — отказ пары, а не «не копия»: файл не открывали."""
    ready.w.held = held("reserve_busy", busy="leaving")
    before = ready.files()
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(b"DUMMY garbage"), "a")
    assert why(e) == ("failed", "reserve_busy")
    assert ready.files() == before, "при занятой паре файл отложен"


def test_inspection_does_not_go_to_the_net(ready):
    data = copy_of(ready)
    ready.api.inspect(ready.blob(data), "a")
    assert ready.w.mail.calls_of("send") == [], "осмотр копии отправил письмо"
