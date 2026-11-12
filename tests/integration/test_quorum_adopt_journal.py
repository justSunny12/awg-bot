"""Эпоха кворума и журнал данных на двух базах (journal/guestj.py, quorum/fence.py,
infra/db/jrn.py): точка расхождения при принятии эпохи по пробе, огороженный гость.

- основа принимает эпоху гостя по пробе голосующего: точка расхождения —
  подтверждённое резервом (её неподтверждённые решения — в хвост, не затираются),
  события гостя после неё применяются, а не теряются;
- гость, под эпохой которого большинство «да» уже было, после перезапуска стартует
  огороженным («жду состав», self/follower): `takeover` от бота резерва эпоху не
  поднимает и вебхук не даёт — ограждение снимают состав и голоса, иначе эпоха + 1
  и вебхук на каждый hello; до первого большинства право записи даёт решение о
  переезде — перезапуск его не отнимает, `takeover` эпоху тоже не поднимает;
- эпоху, которую после гостя взяла основа (её `jstale`, проба кворума, возврат рукой гостя),
  `takeover` не перекрывает — слово повторяется на каждый hello, пока идёт принудительный
  захват; гость, следующий с начала переезда, по `takeover` эпоху берёт, как прежде; передача
  бота рукой основы отметку «отдал» снимает;
- отметка «вебхук не здесь» прошлого запуска — старт без права записи и под эпохой по
  решению о переезде;
- возврат по кнопке при огороженном госте: он отдаёт эпоху основе (holder peer), а не
  остаётся self/follower под прежней e — иначе пробы голосующих сняли бы ограждение,
  и он снова писал бы под той же эпохой, что основа.

Мир — основа «Alpha», резерв «Beta» и гость на трёх базах
(tests/integration/_reserve_jrn_duo.py); процесс открытия — настоящий
(util/rsvjrn/opener), ключи — заглушки.

Цена ошибки: решения, принятые гостем за время аварии, молча исчезают у основы
(базы расходятся); два писателя под одной эпохой; вебхук у перезапущенного гостя, чью
эпоху основа могла забрать, без большинства «да».
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.domain.services import Services
from awgbot.infra import awg

from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_jrn_duo import Duo

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

_START, _FUTURE = "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00"


@pytest.fixture()
def duo(mv, tmp_path, monkeypatch, fake_awg):
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(fake_awg.blocked), raising=False)
    d = Duo(mv, tmp_path, monkeypatch)
    yield d
    d.close()


def _opened(duo) -> None:
    duo.journal_on()
    cid = duo.edit("Иван")
    duo.a.db.update_client_fields(cid, tg_id=7100)
    duo.tick()
    duo.open_guest(button=False)                              # аварийное открытие: гость держатель


def _restart_guest(duo) -> None:
    """Перезапуск процесса гостя: те же база и диск, сервисы с нуля."""
    old = config.GUEST
    config.GUEST = True
    try:
        duo.g = Services(duo.gdb)
    finally:
        config.GUEST = old


# ── точка расхождения при принятии по пробе ─────────────────────────────────

def test_adopting_the_guests_epoch_keeps_my_unconfirmed_decisions_in_the_tail_and_takes_his(duo):
    _opened(duo)
    with duo.as_guest():
        g = duo.gdb.jrn_meta()
    duo.edit("Пётр")                                          # основа отрезана: решение, которого резерв не подтвердил
    a0 = duo.a.db.jrn_meta()
    assert duo.a.db.jrn_last_i() > int(a0["acked"]), "подготовка: нет неподтверждённого решения"
    duo.a.reserve_quorum_adopt(int(g["epoch"]), "пробы a1")   # связь вернулась: проба голосующего с эпохой гостя
    a = duo.a.db.jrn_meta()
    assert (a["holder"], a["role"], a["epoch"]) == ("peer", "follower", int(g["epoch"]))
    assert int(a["applied"]) == int(a0["acked"]), f"применённое не на подтверждённом: {a['applied']} vs acked {a0['acked']}"
    assert [ev.i for ev in duo.a.db.jrn_tail_rows(("hold",))], "неподтверждённые решения основы не отложены в хвост"
    with duo.as_guest():
        cid = duo.gdb.create_client("Гостевой", 3, _START, _FUTURE, "INV-DUMMY-G")
        msgs = duo.g.guest_jrn_tick()
    assert [k for k, _ in msgs if k == "jev"], "подготовка: гость не отдал событие"
    duo.b_to_a(duo.guest_to_b(msgs))
    got = duo.a.db.get_client(cid)
    assert got is not None and got.name == "Гостевой", "решение гостя после принятия эпохи потеряно у основы"


# ── огороженный гость ───────────────────────────────────────────────────────

def _majority_seen(duo) -> None:
    """Под эпохой гостя большинство «да» уже было — правило лидера в силе."""
    with duo.as_guest():
        duo.g.rsv_update("rsv_qlog", armed={"e": int(duo.gdb.jrn_meta()["epoch"])})


def test_takeover_does_not_bump_the_epoch_of_a_guest_that_keeps_the_write_by_the_decision(duo):
    _opened(duo)
    with duo.as_guest():
        m0 = duo.gdb.jrn_meta()
    _restart_guest(duo)
    with duo.as_guest():
        duo.g.reserve_quorum_guest_start()
        assert duo.g.guest_can_take_tg(), "перезапуск до первого большинства отнял право на вебхук"
        for _ in range(3):
            duo.g.guest_jrn_in("takeover", {})
        m1 = duo.gdb.jrn_meta()
        assert (m1["holder"], m1["role"], m1["epoch"]) == ("self", "holder", m0["epoch"]), "takeover поднял эпоху держателя"


def test_takeover_does_not_bump_the_epoch_of_a_fenced_guest(duo):
    _opened(duo)
    _majority_seen(duo)
    with duo.as_guest():
        m0 = duo.gdb.jrn_meta()
    _restart_guest(duo)
    with duo.as_guest():
        duo.g.reserve_quorum_guest_start()
        m1 = duo.gdb.jrn_meta()
        assert (m1["holder"], m1["role"]) == ("self", "follower") and not duo.g.guest_can_take_tg()
        for _ in range(3):
            duo.g.guest_jrn_in("takeover", {})                # бот резерва на каждый hello при tg_take_forced
        m2 = duo.gdb.jrn_meta()
        assert (m2["holder"], m2["role"]) == ("self", "follower"), "takeover снял ограждение «жду состав»"
        assert m2["epoch"] == m0["epoch"], "takeover поднял эпоху уже своей линии"
        assert not duo.g.guest_can_take_tg() and not duo.g.guest_jrn_take_tg(), "вебхук гостю до большинства «да»"


def test_a_fenced_guest_hands_the_epoch_over_on_release(duo):
    _opened(duo)
    _majority_seen(duo)
    _restart_guest(duo)
    with duo.as_guest():
        duo.g.reserve_quorum_guest_start()
        e = duo.gdb.jrn_meta()["epoch"]
        assert duo.gdb.jrn_meta()["role"] == "follower", "подготовка: гость не огорожен"
        body = duo.g.guest_jrn_release()
        m = duo.gdb.jrn_meta()
        assert (m["holder"], m["role"]) == ("peer", "follower"), f"огороженный гость не отдал эпоху: {m['holder']}/{m['role']}"
        assert body["epoch"] == e and m["epoch"] == e + 1, "released несёт не ту эпоху или эпоха основе не + 1"
        assert not duo.g.guest_can_take_tg()


# ── эпоха, которую после гостя взяла основа ────────────────────────────────

def _takeover(duo, times: int = 3) -> dict:
    for _ in range(times):
        duo.g.guest_jrn_in("takeover", {})                    # бот резерва на каждый hello при tg_take_forced
    return duo.gdb.jrn_meta()


def test_a_takeover_does_not_override_the_epoch_the_primary_took_by_jstale(duo):
    _opened(duo)
    with duo.as_guest():
        e = duo.gdb.jrn_meta()["epoch"]
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": e + 1})
        assert duo.gdb.jrn_meta()["holder"] == "peer", "подготовка: гость эпоху основы не принял"
        m = _takeover(duo)
        assert (m["holder"], m["role"], m["epoch"]) == ("peer", "follower", e + 1), f"takeover перекрыл эпоху основы: {m}"
        assert not duo.g.guest_jrn_take_tg() and not duo.g.guest_can_take_tg()
    _restart_guest(duo)
    with duo.as_guest():
        m = _takeover(duo)
        assert (m["holder"], m["epoch"]) == ("peer", e + 1), "после перезапуска гостя takeover перекрыл эпоху основы"


def test_a_takeover_does_not_override_the_epoch_adopted_by_a_probe(duo):
    _opened(duo)
    with duo.as_guest():
        e = duo.gdb.jrn_meta()["epoch"]
        duo.g.reserve_quorum_adopt(e + 1, "DUMMY-voter")
        assert duo.gdb.jrn_meta()["holder"] == "peer", "подготовка: эпоха по пробе не принята"
        m = _takeover(duo)
        assert (m["holder"], m["epoch"]) == ("peer", e + 1), f"takeover перекрыл принятую эпоху: {m}"


def test_a_takeover_does_not_take_back_the_epoch_the_guest_released(duo):
    _opened(duo)
    with duo.as_guest():
        duo.g.guest_jrn_release()
        was = duo.gdb.jrn_meta()
        assert was["holder"] == "peer"
        m = _takeover(duo)
        assert (m["holder"], m["epoch"]) == ("peer", was["epoch"]), "после возврата takeover вернул эпоху гостю"


def test_a_guest_following_from_the_start_takes_the_epoch_by_a_takeover(duo):
    duo.journal_on()
    duo.edit("Иван")
    duo.tick()
    duo.open_guest(button=True)                               # переезд кнопкой: гость следует до передачи бота
    with duo.as_guest():
        was = duo.gdb.jrn_meta()
        assert was["holder"] == "peer", "подготовка: гость не следует"
        m = _takeover(duo, 1)
        assert (m["holder"], m["role"], m["epoch"]) == ("self", "holder", was["epoch"] + 1), m
        assert duo.g.guest_jrn_take_tg(), "эпоха взята, а вебхук не заказан"
        assert _takeover(duo)["epoch"] == was["epoch"] + 1, "повтор takeover поднял эпоху"


def test_a_handover_by_the_primary_lifts_the_yielded_mark(duo):
    _opened(duo)
    with duo.as_guest():
        e = duo.gdb.jrn_meta()["epoch"]
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": e + 1})
        assert duo.g._gj_yielded() == e + 1
        last = int(duo.gdb.jrn_meta()["applied"])
        duo.g.guest_jrn_in("released", {"line": duo.line, "epoch": e + 2, "last": last})
        m = duo.gdb.jrn_meta()
        assert (m["holder"], m["role"]) == ("self", "holder") and m["epoch"] >= e + 2, m
        assert duo.g._gj_yielded() == 0, "передача бота рукой основы отметку «отдал» не сняла"


# ── отметка «вебхук не здесь» на старте ─────────────────────────────────────

def test_the_foreign_mark_of_the_last_run_starts_the_guest_without_the_write_even_before_the_first_majority(duo):
    _opened(duo)
    _restart_guest(duo)
    with duo.as_guest():
        duo.g.__dict__["_guest_hook_foreign"] = True          # отметка прошлого запуска; ограждение за ней лечь не успело
        assert duo.gdb.jrn_meta()["role"] == "holder", "подготовка: ограждение уже стоит"
        duo.g.reserve_quorum_guest_start()
        m = duo.gdb.jrn_meta()
        assert (m["holder"], m["role"]) == ("self", "follower"), "право записи при Telegram у основы"
        assert not duo.g.guest_can_take_tg()


def test_the_webhook_watch_is_fast_only_until_the_first_majority(duo):
    from awgbot.runtime import webhook
    _opened(duo)
    with duo.as_guest():
        assert duo.g.guest_hook_watch_fast(), "до первого большинства надзор не частый"
    _majority_seen(duo)
    with duo.as_guest():
        assert not duo.g.guest_hook_watch_fast()
    fast = [webhook.watch_delay(fast=True) for _ in range(50)]
    slow = [webhook.watch_delay() for _ in range(50)]
    assert max(fast) <= 90 and min(fast) >= 20 and len(set(fast)) > 1, "частый надзор — вне 20–90 с или без разброса"
    assert min(slow) >= 300, "обычный надзор стал частым"


def test_a_guest_fenced_by_the_foreign_mark_takes_the_bot_by_the_explicit_word(duo):
    """Отметка «вебхук не здесь» ограждает базу (держатель без права записи), а снять ограждение может
    только вебхук, снова поставленный здесь: по явному слову бота резерва ставить можно, по обычному —
    нет; после постановки право записи возвращается."""
    _opened(duo)
    with duo.as_guest():
        duo.g.guest_state_in({"name": "Beta"})
        duo.g.guest_webhook_foreign()
        m = duo.gdb.jrn_meta()
        assert (m["holder"], m["role"]) == ("self", "follower"), "подготовка: отметка не оградила базу"
        assert not duo.g.guest_can_take_tg() and not duo.g.guest_tg_may_take(True, False)
        assert duo.g.guest_tg_may_take(True, True), "явное слово бота резерва не даёт поставить вебхук — круг замкнут"
        assert duo.g.guest_webhook_ours()                     # вебхук поставлен
        assert duo.gdb.jrn_meta()["role"] == "holder" and duo.g.guest_can_take_tg()


def test_the_explicit_word_does_not_open_the_bot_to_a_guest_that_follows_the_primary(duo):
    _opened(duo)
    with duo.as_guest():
        duo.g.guest_state_in({"name": "Beta"})
        e = duo.gdb.jrn_meta()["epoch"]
        duo.g.guest_jrn_in("jstale", {"line": duo.line, "e": e + 1})   # эпоху взяла основа
        duo.g.__dict__["_guest_hook_foreign"] = True
        assert not duo.g.guest_tg_may_take(True, True), "гостю, следующему за основой, явное слово открыло вебхук"
