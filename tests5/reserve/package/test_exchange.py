"""Обмен пакетом между основой и вторым сервером: части по сессии, приём и хранение пакета второй стороны на диске,
ответы `pkg_ok` / `pkg_bad`, подтверждённый пакет у основы, отказ второго сервера, замена пакета новым поколением,
`st.pkg`, удаление пакета второй стороны.

Цена ошибки: пакет, принятый без сверки заголовка, — гость поднимается из подменённого или битого пакета; пакет на
диске с правами шире 0600 — шифротекст с ключами пользователей читает любой процесс хоста; новый пакет поверх живого
гостя основы — сбивает поколение возврата; подтверждение, записанное не тому поколению, — основа считает свежим
пакет, которого у второго сервера нет; пакет второй стороны, не переживший перезапуска, — авария сразу после
перезапуска резерва без данных; удаление пары, оставившее пакет на диске, — ключи пользователей лежат у бывшего
напарника.
"""
from __future__ import annotations

import stat
from dataclasses import replace

from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.fsm.views import InView
from awgbot.agent.reserve.package.model import PKG_BAD, PKG_OK, PkgAck, PkgBadBody, PkgBuilt
from awgbot.agent.wire.pair.st import StPkg
from awgbot.agent.wire.pair.words import MAX_CHUNKS, Pkg, PkgBad, PkgOk
from tests5.reserve.package import _make as M
from tests5.reserve.package._make import DNS, K2, M2, MF1, MF2


def ship(rig: M.Rig) -> PkgBuilt:
    built = rig.package.build(force=True)
    assert isinstance(built, PkgBuilt) and rig.package.send() is True
    return built


# ── второй сервер: приём ─────────────────────────────────────────────────────

def test_a_good_package_is_stored_privately_and_confirmed(a, b):
    built = ship(a)
    answer = M.deliver(a, b)
    assert answer == PkgOk(gen=built.gen, fp=built.fp), f"целый пакет не подтверждён: {answer!r}"
    path = b.guest_pkg()
    assert path.read_bytes() == a.blob(), "на диске не тот пакет, что пришёл"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600, "пакет второй стороны на диске не 0600"
    got = b.package.received()
    assert got is not None, "пакет лёг на диск, а чтение «есть ли пакет» говорит «нет»"
    assert (got.gen, got.fp, got.size, got.m_gen, got.mf, got.has_dns, got.db_size) == \
        (built.gen, built.fp, built.size, 1, MF1, False, built.db_size), "отметка принятого пакета не та"
    assert got.at is not None
    assert b.package.st_part() == StPkg(gen=built.gen, fp=built.fp), "`st.pkg` не называет принятый пакет"


def test_the_received_package_names_the_dns_envelope(a, b):
    a.dns = DNS
    ship(a)
    M.deliver(a, b)
    assert b.package.received().has_dns is True, "конверт DNS в пакете есть, а отметка его не называет"


def test_the_received_package_survives_a_restart(a, b):
    built = ship(a)
    M.deliver(a, b)
    before = b.package.received()
    b.rebuild()
    assert b.package.received() == before, "принятый пакет второй стороны пропал после перезапуска"
    assert b.package.st_part() == StPkg(gen=built.gen, fp=built.fp)


def test_a_package_of_a_new_generation_replaces_the_previous_one(a, b):
    first = ship(a)
    M.deliver(a, b)
    a.keys_put(M2, K2, (2, 2), MF2)
    a.package.mark()
    second = ship(a)
    assert M.deliver(a, b) == PkgOk(gen=second.gen, fp=second.fp)
    got = b.package.received()
    assert (got.gen, got.m_gen, got.mf) == (second.gen, 2, MF2), "пакет прежнего поколения ключей не заменён"
    assert second.gen > first.gen
    assert b.guest_pkg().read_bytes() == a.blob(second.gen)
    assert M.seal().open_k(b.guest_pkg().read_bytes(), M2) == K2


def test_a_package_whose_words_do_not_match_its_header_is_refused_and_not_stored(a, b):
    built = ship(a)
    words = [replace(w, gen=built.gen + 1) for w in a.pkg_words()]
    answer = M.deliver(a, b, words)
    assert answer == PkgBad(gen=built.gen + 1, code="print"), f"поколение не сошлось с заголовком: {answer!r}"
    assert b.package.received() is None and not b.guest_pkg().exists(), "несошедшийся пакет лёг на диск"
    assert b.package.st_part() == StPkg(gen=0, fp="")


def test_a_damaged_package_is_refused_by_its_print(a, b):
    built = ship(a)
    words = a.pkg_words()
    w = words[len(words) // 2]
    mid = len(w.blob) // 2
    flipped = w.blob[:mid] + ("0" if w.blob[mid] != "0" else "1") + w.blob[mid + 1:]
    words[len(words) // 2] = replace(w, blob=flipped)
    answer = M.deliver(a, b, words)
    assert isinstance(answer, PkgBad) and answer.code == "print", f"порча байта не поймана: {answer!r}"
    assert answer.gen == built.gen
    assert b.package.received() is None


def test_more_chunks_than_the_channel_carries_is_size(b):
    word = Pkg(gen=1, fp="ab" * 32, i=1, n=MAX_CHUNKS + 1, blob="00", mf=MF1, db_size=10)
    b.package.word_in(word)
    assert b.answers() == [PkgBad(gen=1, code="size")], "пакет больше предела частей не отвергнут кодом size"
    assert b.package.received() is None


def test_while_my_guest_serves_its_users_a_new_package_is_busy_and_the_old_one_stays(a, b):
    first = ship(a)
    M.deliver(a, b)
    b.set_view(InView, state="serving", episode=M.EPISODE, epoch=1, kind="button", by="key")
    a.package.mark()
    second = ship(a)
    assert M.deliver(a, b) == PkgBad(gen=second.gen, code="busy"), "новый пакет принят поверх живого гостя"
    assert b.package.received().gen == first.gen, "пакет поколения возврата заменён при живом госте"


def test_a_package_that_cannot_be_stored_is_store_and_nothing_is_recorded(a, b):
    built = ship(a)
    blocker = b.guest_pkg().parent
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_bytes(b"not a directory")                 # каталог reserve/ занят файлом: на диск не лечь
    assert M.deliver(a, b) == PkgBad(gen=built.gen, code="store"), "пакет, не легший на диск, не назван store"
    assert b.package.received() is None


def test_a_missing_or_foreign_file_means_no_package(a, b):
    ship(a)
    M.deliver(a, b)
    b.guest_pkg().write_bytes(b"garbage" * 100)
    assert b.package.received() is None, "мусор на месте пакета принят за пакет второй стороны"
    b.guest_pkg().unlink()
    assert b.package.received() is None, "файла нет, а пакет «есть»"


def test_dropping_the_received_package_removes_file_and_record(a, b):
    ship(a)
    M.deliver(a, b)
    b.package.in_drop()
    assert b.package.received() is None and not b.guest_pkg().exists(), "пакет бывшей пары остался на диске"
    assert b.package.st_part() == StPkg(gen=0, fp="")
    b.rebuild()
    assert b.package.received() is None, "снятый пакет вернулся после перезапуска"


def test_nothing_received_gives_zeros(b):
    assert b.package.received() is None
    assert b.package.st_part() == StPkg(gen=0, fp="")


# ── основа: ответ второго сервера ────────────────────────────────────────────

def test_the_confirmation_records_the_sent_package_and_tells_the_out_machine(a, b):
    built = ship(a)
    a.package.word_in(M.deliver(a, b))
    sent = a.package.sent()
    assert sent is not None and (sent.gen, sent.fp) == (built.gen, built.fp), "подтверждённый пакет не записан"
    assert sent.at is not None
    assert a.events_of(PKG_OK) == [Event(PKG_OK, PkgAck(gen=built.gen, fp=built.fp))], \
        "автомат переезда не узнал о подтверждении ровно один раз"
    assert a.package.trouble() is None, "пакет подтверждён, а экран говорит, что он не уходит"
    a.rebuild()
    assert a.package.sent() == sent, "подтверждённый пакет забыт после перезапуска"


def test_nothing_sent_reads_none(a):
    assert a.package.sent() is None


def test_a_rejection_tells_the_out_machine_with_the_peer_code(a):
    built = ship(a)
    a.package.word_in(PkgBad(gen=built.gen, code="busy"))
    assert a.events_of(PKG_BAD) == [Event(PKG_BAD, PkgBadBody(gen=built.gen, local=False, peer="busy"))], \
        "автомат переезда не узнал об отказе второго сервера"
    assert a.package.sent() is None, "отвергнутый пакет записан подтверждённым"
    trouble = a.package.trouble()
    assert trouble is not None and trouble.peer == "busy" and trouble.since is not None, \
        "экран не знает, почему второй сервер не принял пакет"


def test_parts_that_do_not_make_bytes_are_parts(b):
    """Части сложились, но текст не hex: «части не сложились» — `parts`, а не порча отпечатка."""
    for i, blob in enumerate(("0g", "ab")):
        b.package.word_in(Pkg(gen=3, fp="ab" * 32, i=i, n=2, blob=blob, mf=MF1, db_size=10))
    assert b.answers() == [PkgBad(gen=3, code="parts")], "несложившиеся части не названы кодом parts"
    assert b.package.received() is None


def test_the_print_of_m_is_taken_in_any_case_and_anything_else_is_empty(a, b):
    ship(a)
    M.deliver(a, b, [replace(w, mf=MF1.upper()) for w in a.pkg_words()])
    assert b.package.received().mf == MF1, "отпечаток `M` в верхнем регистре не принят"
    a.package.mark()
    ship(a)
    M.deliver(a, b, [replace(w, mf="DUMMY-not-a-hex") for w in a.pkg_words()])
    assert b.package.received().mf == "", "не отпечаток записан отпечатком `M`"
