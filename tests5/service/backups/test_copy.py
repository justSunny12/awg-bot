"""Снятие копии кнопкой (`make`) и каталог копий (`open`): состав выгрузки, права файла, пределы каталога,
следы интерфейса, отказ службы хоста, письмо с копией.

Цена ошибки: копия без конфига, который служба хоста не прочла, выглядит полной — после восстановления сервер
без интерфейса; файл копии с ключами читается кем угодно на хосте; каталог копий растёт без предела или
вытесняет последнюю годную копию; без бота копия не снимается вовсе; письмо «ушло», а копия не дошла никуда.
"""
from __future__ import annotations

import os
import stat

import pytest

from awgbot.proto.errors import ApiError
from tests5.kit import T0

from ._make import BOX, MAIN, PHRASE, at, why


@pytest.fixture
def ready(b):
    b.phrase(PHRASE)
    return b


# ── без фразы ────────────────────────────────────────────────────────────────

def test_without_a_phrase_no_copy_is_made(b):
    before = b.files()
    with pytest.raises(ApiError) as e:
        b.api.make()
    assert why(e) == ("failed", "no_phrase")
    assert b.files() == before, "без фразы на диске появился файл"


# ── снятая копия ─────────────────────────────────────────────────────────────

def test_a_copy_is_one_file_in_the_catalog_with_mode_0600(ready):
    made = ready.api.make()
    assert made.names and made.partial is False
    assert made.made_at == at(T0), "момент копии — не момент снятия"
    assert made.mailed_to is None and made.mail_failed is False, "при канале «чат» копия ушла письмом"
    for name in made.names:
        path = ready.dir / name
        assert path.is_file(), f"файла копии {name} нет в каталоге копий"
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600, f"{name}: файл с ключами открыт не только владельцу"


def test_open_gives_the_very_file_of_the_copy(ready):
    made = ready.api.make()
    for name in made.names:
        assert ready.copy_bytes(name) == (ready.dir / name).read_bytes()


@pytest.mark.parametrize("name", ["no-such-copy.tar.gpg", "../db/agent.db", "agent.db"])
def test_open_of_what_is_not_a_copy_is_no_file(ready, name):
    """Чтение каталога копий не отдаёт ни чужого имени, ни файла вне каталога."""
    ready.api.make()
    with pytest.raises(ApiError) as e:
        ready.api.open(name)
    assert why(e) == ("failed", "no_file")


def test_the_export_asks_the_main_interface_and_no_pair_when_there_is_none(ready):
    ready.api.make()
    calls = ready.w.host.calls_of("files.export")
    assert len(calls) == 1, "выгрузка файлов хоста — не один раз на копию"
    assert calls[0]["kind"] == "backup" and calls[0]["main"] == MAIN
    assert tuple(calls[0]["links"]) == () and calls[0]["extra"] is None


def test_the_link_of_the_pair_goes_into_the_export(ready):
    ready.w.pair_link = "awgpair0"
    ready.api.make()
    assert ready.w.host.calls_of("files.export")[0]["extra"] == "awgpair0", "конфиг линка пары не в копии"


def test_the_interface_traces_are_asked_from_the_bot_for_all(ready):
    ready.api.make()
    assert ready.w.telegram.calls_of("ui_export") == [{"scope": "all"}]


def test_without_the_bot_the_copy_is_made_whole_without_traces(ready):
    """Бота нет или не ответил — копия без файла следов, не частичная и не отказ."""
    ready.w.ui_ok = False
    made = ready.api.make()
    assert made.names and made.partial is False, "без бота копия частичная или не снята"


# ── отказ службы хоста ───────────────────────────────────────────────────────

def test_an_unread_config_refuses_the_copy_and_names_the_file(ready):
    """Конфиг, который служба хоста не прочла, отменяет копию, а не выпадает из неё молча."""
    first = ready.api.make()
    ready.st.clock.shift(minutes=1)
    before = ready.files()
    ready.w.host.reset("files.export").refuse("files.export", "failed", why="read",
                                              path="/etc/amnezia/amneziawg/awg0.conf", detail="EACCES")
    with pytest.raises(ApiError) as e:
        ready.api.make()
    assert e.value.name == "failed" and e.value.data["why"] == "host", "отказ выгрузки — не код host"
    assert e.value.data["op"] == "files.export" and e.value.data["host_why"] == "read", \
        "отказ не несёт причины службы хоста полем host_why"
    assert e.value.data["path"] == "/etc/amnezia/amneziawg/awg0.conf", "отказ не называет непрочитанный файл"
    assert ready.files() == before, "после отказа выгрузки на диске остался новый файл"
    assert ready.copy_bytes(first.names[0]), "прежняя копия пропала после отказа"


def test_an_unknown_interface_also_refuses_the_copy(ready):
    ready.w.host.reset("files.export").refuse("files.export", "invalid", why="unknown")
    with pytest.raises(ApiError) as e:
        ready.api.make()
    assert why(e) == ("failed", "host") and e.value.data["code"] == "invalid"


def test_after_the_host_heals_the_next_copy_is_made(ready):
    """Повтор после отказа: ничего не застряло — следующая копия снимается."""
    ready.w.host.reset("files.export").refuse("files.export", "failed", why="read", path="/etc/x.conf")
    with pytest.raises(ApiError):
        ready.api.make()
    from ._make import export_tar, fd_of
    ready.w.host.reset("files.export").answer_with("files.export",
                                                   lambda **kw: fd_of(export_tar(), ready.tmp / "ex", "tar"))
    assert ready.api.make().names


# ── снимок базы не снялся: частичная копия ───────────────────────────────────

def _no_snapshot(b, monkeypatch) -> None:
    """Снимок базы (`Kernel.copy_to` ядра) не снимается: копия без базы."""
    def refuse(path):
        raise OSError(28, "DUMMY: no space left on device")
    monkeypatch.setattr(b.st.kernel, "copy_to", refuse)


def test_without_a_database_snapshot_the_copy_is_partial(ready, monkeypatch):
    _no_snapshot(ready, monkeypatch)
    made = ready.api.make()
    assert made.partial is True and made.names, "копия без базы не названа частичной"
    assert ready.copy_bytes(made.names[0]), "частичная копия не легла в каталог"


def test_partial_copies_do_not_push_out_the_last_full_one(ready, monkeypatch):
    full = ready.api.make().names[0]
    _no_snapshot(ready, monkeypatch)
    for _ in range(6):
        ready.st.clock.shift(hours=1)
        ready.api.make()
    assert ready.copy_bytes(full), "частичные копии вытеснили последнюю полную"


# ── каталог: последние пять ──────────────────────────────────────────────────

def test_the_catalog_keeps_the_last_five_copies(ready):
    names = []
    for _ in range(7):
        names.extend(ready.api.make().names)
        ready.st.clock.shift(hours=1)
    for old in names[:-5]:
        with pytest.raises(ApiError) as e:
            ready.api.open(old)
        assert why(e) == ("failed", "no_file"), f"копия {old} сверх пяти не вытеснена"
    for kept in names[-5:]:
        assert ready.copy_bytes(kept), f"копия {kept} из последних пяти вытеснена"


# ── письмо с копией ──────────────────────────────────────────────────────────

def test_with_the_mail_channel_the_copy_is_mailed_by_the_action(make):
    b = make(settings={"app.scheduler.backup_channel": "email"})
    b.w.mailbox()
    b.phrase(PHRASE)
    made = b.api.make()
    assert made.mailed_to == BOX and made.mail_failed is False
    sent = b.w.mail.calls_of("send")
    assert len(sent) == 1 and sent[0]["kind"] == "copy", "копия не ушла письмом вида «копия»"
    assert sorted(os.path.basename(p) for p in sent[0]["files"]) == sorted(made.names), \
        "письмо несёт не те файлы, что сняты"
    assert all(os.path.dirname(p) == str(b.dir) for p in sent[0]["files"]), "вложение — не из каталога копий"


def test_a_failed_letter_leaves_the_copy_waiting_for_the_chat(make):
    b = make(settings={"app.scheduler.backup_channel": "email"})
    b.w.mailbox()
    b.w.mail_ok = False
    b.phrase(PHRASE)
    made = b.api.make()
    assert made.mail_failed is True and made.mailed_to is None, "письмо не ушло, а копия считается отправленной"
    assert b.copy_bytes(made.names[0]), "копия, не ушедшая письмом, не ждёт в каталоге"


def test_the_mail_channel_without_a_box_does_not_mail(make):
    """Почта — только при настроенном ящике: без ящика копия ждёт чата."""
    b = make(settings={"app.scheduler.backup_channel": "email"})
    b.phrase(PHRASE)
    made = b.api.make()
    assert made.mailed_to is None
    assert b.w.mail.calls_of("send") == [], "письмо без ящика"


def test_the_chat_channel_never_mails(ready):
    ready.w.mailbox()
    made = ready.api.make()
    assert made.mailed_to is None and ready.w.mail.calls_of("send") == []


# ── раздел ───────────────────────────────────────────────────────────────────

def test_the_state_names_the_channel_and_no_gateways(make):
    b = make(settings={"app.scheduler.backup_channel": "telegram"})
    s = b.api.state()
    assert (s.channel, s.has_slots, s.slots, s.busy) == ("telegram", False, [], None)
    assert s.last_month == "" and s.event_at is None, "свежий сервер говорит о месячной копии или изменении"


def test_the_state_names_the_pair_invitation_as_busy(b):
    b.w.invite_live = True
    s = b.api.state()
    assert s.busy is not None and (s.busy.kind, s.busy.slot) == ("pair", None), \
        "копия при живом приглашении пары не ждёт"
