"""Осмотр присланной копии (`inspect`): своя копия годится и откладывается под отпечатком, чужая, старая,
новее установленного, не той фразы и не копия вовсе — отказ названным кодом; пара мешает — до расшифровки.

Цена ошибки: копия, снятая на выпуске новее установленного, восстанавливается старым кодом (база новее кода);
копия 4.x принимается и ломает данные; копия чужого администратора из чата переписывает сервер; отложенная
копия с
ключами живёт на диске дольше часа.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.backups import _crypto, _label
from awgbot.proto.errors import ApiError

from ._make import ADMIN, OTHER_PHRASE, OTHER_TG, PHRASE, RELEASE, export_tar, participant, plain_tar, sealed, why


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
    assert got.plan.slots == [], "у сервера без шлюзов план несёт слоты"
    assert got.plan.empty is False, "своя копия той же линии — «пустой сервер»: шлюзы встали бы из копии"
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


@pytest.mark.parametrize("junk", [b"", b"DUMMY not a copy at all", bytes(range(256)) * 4, export_tar()],
                         ids=["empty", "text", "bytes", "plain-tar"])
def test_a_file_not_encrypted_as_a_copy_is_open_and_nothing_is_deferred(ready, junk):
    """Не зашифрован как копия (открытый архив, мусор, пустой файл) — `open`."""
    before = ready.files()
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(junk), "awg-bot-backup-main-20260101_120000.tgz")
    assert why(e) == ("failed", "open"), f"не зашифрованный файл — отказ {e.value.data!r}"
    assert ready.files() == before, "отвергнутый файл отложен на диске"


@pytest.mark.parametrize("inner", [b"DUMMY decrypted but not an archive", plain_tar({"etc/x.conf": b"DUMMY"})],
                         ids=["junk", "tar-without-label"])
def test_a_decrypted_file_that_is_not_a_copy_is_not_backup(ready, inner):
    """Расшифрован своей фразой, а внутри не копия сервера AWG — `not_backup`."""
    before = ready.files()
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(sealed(inner, PHRASE)), "a")
    assert why(e) == ("failed", "not_backup"), f"расшифрованный не-копия — отказ {e.value.data!r}"
    assert ready.files() == before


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


@pytest.mark.parametrize("kind", ["label-4.2.0", "gateway-label", "random-key"])
def test_any_copy_of_4x_is_one_too_old_whatever_its_form(ready, kind):
    """Вида прежней копии не узнают: метка формы 4.2.0, метка шлюза, файл другого режима шифрования — один ответ."""
    if kind == "random-key":
        data = _crypto.MAGIC + b"R" + b"\x5a" * 200
    else:
        label = ({"schema": 2, "version": "4.2.0"} if kind == "label-4.2.0"
                 else {"schema": _label.SCHEMA, "role": "gw", "version": "4.2.0"})
        data = sealed(plain_tar({_label.NAME: json.dumps(label).encode()}), PHRASE)
    before = ready.files()
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(data), "awg-bot-backup-20260115_120000.tgz.enc")
    assert why(e) == ("failed", "too_old"), e.value.data
    assert ready.files() == before, "отвергнутая копия тронула хранилище копий"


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


def test_a_copy_without_an_admin_is_own_for_anyone(ready):
    """В копии администратора не было — сверять не по чему: копия своя."""
    ready.w.admin = None
    data = copy_of(ready)
    ready.w.admin = participant(2, OTHER_TG)
    assert ready.api.inspect(ready.blob(data), "a").fp


def test_a_copy_of_another_server_onto_an_empty_one_is_clean(b, make):
    b.phrase(PHRASE)
    data = copy_of(b)
    other = make("other")
    other.phrase(PHRASE)
    assert other.api.inspect(other.blob(data), "a").plan.line == "clean", \
        "копия другого сервера на сервер без пользователей — не «чистый сервер»"


def test_a_copy_of_another_awg_generation_is_refused(ready):
    data = copy_of(ready)
    ready.w.generation = 3
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(data), "a")
    assert why(e) == ("failed", "copy_generation")
    assert e.value.data.get("version") == RELEASE, "отказ правила приёма не называет выпуск копии"


def _schema(b, *, step: int | None = None, rev: int | None = None) -> None:
    """Номер схемы (`user_version`) и редакция последнего шага (`application_id`) в заголовке базы сервера —
    как у базы, которую довёл другой код: снятая с неё копия несёт их в своей базе."""
    import sqlite3
    with sqlite3.connect(b.db) as con:
        if step is not None:
            con.execute(f"PRAGMA user_version = {int(step)}")
        if rev is not None:
            con.execute(f"PRAGMA application_id = {int(rev)}")


def _code_base() -> tuple[int, int]:
    from awgbot.agent.kernel import migrate
    return migrate.latest(), (migrate.STEPS[-1].rev if migrate.STEPS else 0)


def test_a_copy_with_a_newer_schema_than_the_code_is_refused(ready):
    step, _ = _code_base()
    _schema(ready, step=step + 1)
    data = copy_of(ready)
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(data), "a")
    assert why(e) == ("failed", "schema_newer")


def test_a_copy_of_an_intermediate_build_is_refused(ready):
    """Тот же номер схемы, другая редакция шага — копия промежуточной сборки: её база этой версии не подходит."""
    step, rev = _code_base()
    _schema(ready, step=step, rev=rev + 1)
    data = copy_of(ready)
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(data), "a")
    assert why(e) == ("failed", "build_copy")


def test_a_copy_without_its_database_is_unreadable(ready, monkeypatch):
    """Частичная копия (снимок базы не снялся) — восстанавливать нечего: база в копии не читается."""
    def refuse(path):
        raise OSError(28, "DUMMY: no space left on device")
    monkeypatch.setattr(ready.st.kernel, "copy_to", refuse)
    made = ready.api.make()
    assert made.partial is True
    before = ready.files()
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(ready.copy_bytes(made.names[0])), "a")
    assert why(e) == ("failed", "db_unreadable")
    assert e.value.data.get("version") == RELEASE
    assert ready.files() == before, "копия без базы отложена"


def test_inspection_does_not_go_to_the_net(ready):
    data = copy_of(ready)
    ready.api.inspect(ready.blob(data), "a")
    assert ready.w.mail.calls_of("send") == [], "осмотр копии отправил письмо"


# ── терминал хоста и фраза аргументом ────────────────────────────────────────
TERMINAL = "cli:root"


def test_from_the_terminal_a_copy_of_another_admin_is_accepted(ready):
    """С терминала чужую копию восстановить можно: администратор копии не сверяется."""
    data = copy_of(ready)
    ready.w.admin = participant(2, OTHER_TG)
    ready.st.act_as(TERMINAL)
    assert ready.api.inspect(ready.blob(data), "a").fp, "терминалу отказано в чужой копии"


def test_a_phrase_named_by_the_call_opens_a_copy_on_a_server_without_a_phrase(b, make):
    """Новый сервер: фразы в базе нет, терминал её знает — копия открывается ею, фраза базы не появляется."""
    b.phrase(PHRASE)
    data = copy_of(b)
    fresh = make("fresh")
    fresh.w.admin = None
    fresh.st.act_as(TERMINAL)
    got = fresh.api.inspect(fresh.blob(data), "a", PHRASE)
    assert got.plan.line == "clean" and fresh.api.restore_ready(got.fp).file is True
    fresh.st.act_as(ADMIN)
    assert fresh.api.state().encryption is False, "фраза из вызова осмотра стала фразой копий сервера"


def test_a_phrase_named_by_the_call_wins_over_the_phrase_of_the_base_and_leaves_it(ready):
    data = copy_of(ready)
    ready.phrase(OTHER_PHRASE)
    assert ready.api.inspect(ready.blob(data), "a", PHRASE).fp, "фраза из вызова не расшифровала копию"
    with pytest.raises(ApiError) as e:
        ready.api.inspect(ready.blob(data), "a")
    assert why(e) == ("failed", "wrong_phrase"), "фраза базы сменилась на фразу из вызова"
    fresh = copy_of(ready)
    assert _crypto.decrypt(fresh, OTHER_PHRASE), "новая копия снята не фразой базы"


@pytest.mark.parametrize("phrase", ["DUMMY-not-that-phrase", "   "], ids=["other", "blank"])
def test_a_wrong_phrase_named_by_the_call_is_wrong_phrase_never_no_phrase(b, make, phrase):
    b.phrase(PHRASE)
    data = copy_of(b)
    fresh = make("fresh")
    with pytest.raises(ApiError) as e:
        fresh.api.inspect(fresh.blob(data), "a", phrase)
    assert why(e) == ("failed", "wrong_phrase")
    assert not any(n.startswith("backups/restore/") for n in fresh.files()), "отвергнутая копия отложена"


def test_the_deferred_copy_is_not_under_the_phrase(ready):
    """Отложенная копия лежит под одноразовым ключом: фраза её не открывает, а фразы на диске нет."""
    fp = ready.api.inspect(ready.blob(copy_of(ready)), "a").fp
    stashed = sorted((ready.dir / "restore").iterdir())
    assert [p.name for p in stashed] == [f"pending-{fp}.bin", f"pending-{fp}.json"]
    blob = stashed[0].read_bytes()
    with pytest.raises(Exception):
        _crypto.decrypt(blob, PHRASE)
    for p in stashed:
        assert PHRASE.encode() not in p.read_bytes(), f"{p.name}: фраза на диске"
        assert p.stat().st_mode & 0o777 == 0o600
