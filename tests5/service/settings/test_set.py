"""Запись настройки операцией `settings.set`: проверка по объявлению, отказ и что видят владелец и интерфейс.

Цена ошибки: с экрана записывается значение вне пределов, и модуль работает на нём; старая кнопка
бота пишет незнакомый ключ, и он ложится в файл мусором; запись молча не состоялась, а экран говорит
«сохранено»; запись теряет комментарии человека; владелец ключа не узнаёт о смене и работает
по-старому; бот не перечитывает пояс и настройки показа.
"""
from __future__ import annotations

import pytest

from awgbot.agent.notify.mail import model as mail_model
from awgbot.agent.settings import model as settings_model
from awgbot.agent.settings import _parse
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.errors import ApiError

from . import _make
from ._make import CHANGED

MON = settings_model.MONITOR_MINUTES
ADMIN = "telegram:100200300"


@pytest.fixture
def st(tmp_path):
    stand = _make.stand(tmp_path, values={MON: 5, _make.STEP: 30}, comment="правил человек")
    stand.act_as(ADMIN)
    return stand


def _refusal(st, key, text):
    with pytest.raises(ApiError) as e:
        st.api.set(key, text)
    return e.value


def test_a_valid_value_is_written_and_goes_into_force_at_once(st):
    got = st.api.set(MON.key, "7")
    assert (got.key, got.kind, got.text, got.refused) == (MON.key, "int", "7", False)
    assert st.files.get(MON) == 7, "записанное не стало действующим"
    assert "monitor_minutes: 7" in _make.path_of(st.root, MON).read_text(encoding="utf-8")


def test_the_write_keeps_the_comments_of_the_human(st):
    st.api.set(MON.key, "7")
    assert "# правил человек" in _make.path_of(st.root, MON).read_text(encoding="utf-8"), \
        "запись настройки стёрла комментарий человека"


def test_after_the_write_the_owner_reacts_and_the_interfaces_get_a_signal(st):
    st.api.set(MON.key, "7")
    assert st.changed == [MON.key], "владелец ключа не узнал о записи (или узнал дважды)"
    sig, = [s for s in st.events.signalled if s.name == CHANGED]
    assert sig.fields["keys"] == [MON.key]


@pytest.mark.parametrize("decl, text, why", [
    (MON, "0", "range"),
    (MON, "1441", "range"),
    (MON, "часто", "format"),
    (_make.MODE, "warp", "choice"),
    (_make.LABEL, "длинное-имя", "long"),
    (_make.TARGET, "10.8.1.300", "ip_typo"),
    (_make.PEER, "10.8.1.300", "address"),
    (_make.TARGET, "не адрес!", "host"),
    (_make.TARGET, "2001:db8::1", "host"),
    (_make.TARGET, "fe80::1%eth0", "host"),
    (mail_model.RESUME_ADDRESS, "not-a-mail", "address"),
])
def test_a_value_out_of_the_declaration_is_refused_and_nothing_changes(st, decl, text, why):
    before = st.files.get(decl)
    file_before = _make.path_of(st.root, decl).read_text(encoding="utf-8") \
        if _make.path_of(st.root, decl).exists() else None
    err = _refusal(st, decl.key, text)
    assert (err.name, err.data.get("why")) == ("invalid", why), f"не тот отказ: {err!r}"
    assert st.files.get(decl) == before, "отвергнутое значение подействовало"
    after = _make.path_of(st.root, decl).read_text(encoding="utf-8") if _make.path_of(st.root, decl).exists() else None
    assert after == file_before, "отвергнутое значение легло в файл"
    assert st.changed == [] and CHANGED not in st.events.signals(), "реакция и сигнал по отвергнутой записи"


def test_the_range_refusal_names_the_bounds(st):
    err = _refusal(st, MON.key, "5000")
    assert (err.data.get("lo"), err.data.get("hi")) == (1, 1440), "отказ «вне пределов» без пределов"


def test_the_choice_refusal_names_the_choices(st):
    err = _refusal(st, _make.MODE.key, "warp")
    assert set(err.data.get("choices") or ()) == {"fast", "slow"}


def test_an_empty_address_is_allowed_where_the_form_allows_empty(st):
    """Второй адрес резолвера может быть пуст: форма `ip_or_empty`."""
    assert st.api.set(_make.PEER.key, "").text == ""
    assert st.api.set(_make.PEER.key, "192.0.2.10").text == "192.0.2.10"


def test_an_undeclared_key_is_refused_and_not_written(st):
    err = _refusal(st, "app.health.nosuch", "true")
    assert (err.name, err.data.get("why")) == ("invalid", "key"), "незнакомый ключ записан тумблером"
    assert "nosuch" not in _make.path_of(st.root, _make.STEP).read_text(encoding="utf-8")


def test_a_key_not_of_the_dotted_form_is_refused(st):
    err = _refusal(st, "monitor", "1")
    assert (err.name, err.data.get("why")) == ("invalid", "key")


def test_a_key_without_settable_takes_only_a_toggle_over_a_toggle_or_nothing(tmp_path):
    st = _make.stand(tmp_path, values={_make.COUNT: 3})
    st.act_as(ADMIN)
    assert st.api.set(_make.FLAG.key, "true").text == "true", "тумблер поверх пустого места не записан"
    assert st.api.set(_make.FLAG.key, "false").text == "false", "тумблер поверх тумблера не записан"
    err = _refusal(st, _make.COUNT.key, "true")
    assert (err.name, err.data.get("why")) == ("invalid", "not_toggle"), \
        "старая кнопка-тумблер переписала число под ключом без settable"
    assert st.files.get(_make.COUNT) == 3


@pytest.mark.parametrize("decl, held", [(_make.COUNT, None), (_make.COUNT, 1), (_make.LIST, None), (_make.NOTE, None)],
                         ids=["число-пусто", "число-1", "список-пусто", "слово-пусто"])
def test_a_toggle_does_not_go_under_a_key_without_settable_of_another_kind_even_over_nothing(tmp_path, decl, held):
    """Ключ без `settable` не вида «тумблер» тумблер не принимает — ни поверх пустого места, ни поверх
    числа, похожего на слово тумблера (1): запись кладёт значение в память как есть, и владелец числового
    ключа прочёл бы `true` числом 1 (порт канала шлюзов — 1)."""
    st = _make.stand(tmp_path, values={} if held is None else {decl: held})
    st.act_as(ADMIN)
    before = st.files.get(decl)
    err = _refusal(st, decl.key, "true")
    assert (err.name, err.data.get("why")) == ("invalid", "not_toggle"), "тумблер записан под ключ без settable не вида bool"
    f = _make.path_of(st.root, decl)
    assert held is not None or not f.exists() or decl.key.rsplit(".", 1)[1] not in f.read_text(encoding="utf-8"), \
        "тумблер лёг в файл"
    assert st.files.get(decl) == before, "значение в памяти сменилось"


def test_a_key_without_settable_takes_no_word_but_a_toggle(st):
    """Ключ без `settable` с экрана пишется только тумблером: слово не того вида — отказ вида (как в 4.2)."""
    err = _refusal(st, _make.COUNT.key, "5")
    assert (err.name, err.data.get("why")) == ("invalid", "format"), "ключ без settable записан с экрана не тумблером"
    assert "count" not in _make.path_of(st.root, _make.COUNT).read_text(encoding="utf-8")


def test_the_owner_check_refusal_reaches_the_caller_as_the_owner_named_it(tmp_path):
    def no_box(text: str) -> object:
        raise ApiError("failed", {"why": mail_model.NO_MAILBOX})

    st = _make.stand(tmp_path, checks={mail_model.FALLBACK.key: no_box})
    st.act_as(ADMIN)
    err = _refusal(st, mail_model.FALLBACK.key, "true")
    assert (err.name, err.data.get("why")) == ("failed", "no_mailbox"), "отказ владельца подменён"
    assert st.files.get(mail_model.FALLBACK) is False, "аварии на e-mail включились без ящика"


def test_the_owner_check_gives_the_value_for_the_file(tmp_path):
    """Проверка владельца у ключа есть — значение для файла даёт она (как «never» у расписания обновлений)."""
    st = _make.stand(tmp_path, checks={_make.MODE.key: lambda text: text.lower()})
    st.act_as(ADMIN)
    st.api.set(_make.MODE.key, "Slow")
    assert st.files.get(_make.MODE) == "slow", "в силу вошло не то, что отдала проверка владельца"
    assert st.owners.calls_of("checked") == [{"key": _make.MODE.key, "text": "Slow"}], \
        "проверка владельца не позвана тем словом, что ввёл человек"


def test_the_value_of_the_owner_check_still_keeps_to_the_declaration(tmp_path):
    """Значение проверки владельца вне ряда объявления не пишется: следующая сверка файла его бы не приняла."""
    st = _make.stand(tmp_path, checks={_make.MODE.key: lambda text: text.upper()})
    st.act_as(ADMIN)
    err = _refusal(st, _make.MODE.key, "slow")
    assert (err.name, err.data.get("why")) == ("invalid", "choice")
    assert st.files.get(_make.MODE) == "fast" and st.changed == []


def test_the_owner_check_of_a_key_without_settable_still_keeps_to_the_kind(tmp_path):
    """И у ключа без `settable` значение проверки владельца не того вида не пишется: в памяти под
    тумблером оказалось бы слово."""
    st = _make.stand(tmp_path, checks={_make.FLAG.key: lambda text: "maybe"})
    st.act_as(ADMIN)
    err = _refusal(st, _make.FLAG.key, "true")
    assert (err.name, err.data.get("why")) == ("invalid", "format")
    assert st.files.get(_make.FLAG) is False and st.changed == []


def test_a_word_not_of_the_kind_does_not_reach_the_owner_check(tmp_path):
    """Тумблер с проверкой владельца: слово не «true»/«false» — отказ вида, владелец его не разбирает."""
    st = _make.stand(tmp_path, checks={mail_model.FALLBACK.key: lambda text: text == "true"})
    st.act_as(ADMIN)
    err = _refusal(st, mail_model.FALLBACK.key, "maybe")
    assert (err.name, err.data.get("why")) == ("invalid", "format"), "слово не тумблером записано как «выключено»"
    assert st.owners.calls_of("checked") == []


def test_a_write_clears_the_refused_mark_of_a_hand_edit(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5000})
    st.act_as(ADMIN)
    assert st.api.get([MON.key])[0].refused is True
    got = st.api.set(MON.key, "8")
    assert got.refused is False and st.api.get([MON.key])[0].refused is False
    assert st.files.get(MON) == 8, "записанное поверх непринятого не стало действующим"


def test_a_file_broken_by_hand_refuses_the_write_and_keeps_its_content(st):
    path = _make.path_of(st.root, _make.STEP)
    broken = "health:\n  step: 30\n  mode: [slow\n"
    path.write_text(broken, encoding="utf-8")
    err = _refusal(st, _make.STEP.key, "40")
    assert (err.name, err.data.get("why")) == ("failed", "unwritable")
    assert err.data.get("file") == "agent/health.yaml" and isinstance(err.data.get("line"), int), \
        "отказ записи без файла и строки — человеку не найти, что поправить"
    assert "detail" not in err.data, "текст исключения ушёл полем отказа"
    assert path.read_text(encoding="utf-8") == broken, "запись испортила файл, сломанный руками"
    assert st.files.get(_make.STEP) == 30, "прежнее принятое значение потеряно"


def test_a_second_write_of_the_same_value_changes_nothing(st):
    st.api.set(MON.key, "7")
    text = _make.path_of(st.root, MON).read_text(encoding="utf-8")
    st.api.set(MON.key, "7")
    assert _make.path_of(st.root, MON).read_text(encoding="utf-8") == text
    assert st.files.get(MON) == 7


def test_a_zone_is_written_in_its_plain_form_and_goes_into_force_at_once(st):
    zone = settings_model.TIMEZONE.key
    assert st.api.set(zone, "UTC+07:00").text == "UTC+7"
    assert (st.api.zone().name, st.files.tz()) == ("UTC+7", "UTC+7"), "новый пояс ждёт перезапуска"
    assert st.api.set(zone, "").text == "" and st.api.zone().source == "host"


def test_a_word_that_is_no_zone_is_refused_and_the_zone_stays(st):
    zone = settings_model.TIMEZONE.key
    st.api.set(zone, "Europe/Berlin")
    with pytest.raises(ApiError) as e:
        st.api.set(zone, "Mars/Olympus")
    assert (e.value.name, e.value.data["why"]) == ("invalid", "format")
    assert st.api.zone().name == "Europe/Berlin"


@pytest.mark.parametrize("text,ok", [("email", True), (" Email ", True), ("emial", False)])
def test_a_custom_key_with_choices_keeps_to_them(text, ok):
    """Вид `custom` разбирает владелец, но опечатка в ряду объявления не принимается ни записью, ни из файла."""
    decl = Setting("app.health.where", "telegram", Limits("custom", choices=("telegram", "email")), "agent/health.yaml")
    for read in (_parse.parse, _parse.from_file):
        if ok:
            assert read(decl, text) == text
        else:
            with pytest.raises(_parse.Bad):
                read(decl, text)
