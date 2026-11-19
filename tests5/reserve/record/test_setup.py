"""Настройка записи: имя, провайдер, токен, снимок без секретов и конверт пакету.

Цена ошибки: токен прежнего провайдера, оставшийся после смены, уходит не тому (секрет Cloudflare — в запросы
DuckDNS); итог проверки прежнего провайдера показан как свежий — администратор верит, что запись правится, а при
аварии смена срывается; токен с пробелом или чужой формы принят — аварийный переезд не сменит запись, и узнают об этом
в аварию; DynDNS2 с закодированными логином и паролем — провайдер отвечает badauth; ключ настройки, записанный мимо
перехода автомата, — смена провайдера посреди шага записи меняет провайдера у идущей смены или автомат не узнаёт о
настройке; токен в снимке экрана — утечка в журнал и чат; конверт без токена — резерв при открытии не сменит запись.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.record.model import TOKEN_MAX, DnsConf, RecordRefused
from awgbot.agent.reserve.record.table_model import ProviderSet, TokenSet
from tests5.reserve.record import _make as M
from tests5.reserve.record._make import DYN_PASS, DYN_SERVER, DYN_URL, DYN_USER, NAME, OWN, TOKEN


# ── имя и провайдер по умолчанию ─────────────────────────────────────────────
def test_the_record_is_the_own_host_name(rig):
    assert rig.record.name() == NAME


def test_an_address_instead_of_a_name_means_there_is_no_record(rig):
    rig.address_host(OWN)
    assert rig.record.name() == "", "адрес вместо имени принят за имя записи — бот будет «менять» несуществующее"
    assert rig.record.facts().name == ""


def test_until_chosen_the_provider_is_manual_and_nothing_is_automatic(rig):
    facts = rig.record.facts()
    assert rig.record.provider() == "manual"
    assert (facts.provider, facts.has_token, facts.automatic, facts.checked, facts.probed) == \
        ("manual", False, False, None, None)


def test_a_provider_without_a_token_is_not_automatic(rig):
    """Без токена бот запись не сменит: переезд обязан ждать человека."""
    rig.configure("cloudflare")
    facts = rig.record.facts()
    assert rig.record.provider() == "cloudflare"
    assert (facts.provider, facts.has_token, facts.automatic) == ("cloudflare", False, False)
    rig.record.token_put(TOKEN)
    facts = rig.record.facts()
    assert (facts.has_token, facts.automatic) == (True, True)


def test_manual_with_a_token_is_still_not_automatic(rig):
    """«Вручную» — запись меняет человек, какой бы токен ни лежал."""
    rig.configure("manual")
    try:
        rig.record.token_put(TOKEN)
    except RecordRefused:
        pass                                             # токен «вручную» не нужен: отказ — тоже по договору
    assert rig.record.facts().automatic is False, "«вручную» с токеном — бот возьмётся менять запись сам"


# ── смена провайдера ─────────────────────────────────────────────────────────
def test_another_provider_forgets_the_token_login_and_server_of_the_previous(rig):
    rig.configure("dyndns2", DYN_URL)
    rig.record.provider_put("duckdns")
    assert rig.record.facts().has_token is False, "секрет прежнего провайдера остался"
    env = rig.record.envelope()
    if env is not None:
        assert (env.token, env.user, env.server) == ("", "", ""), f"конверт несёт секрет прежнего провайдера: {env!r}"


def test_the_same_provider_again_keeps_the_token(rig):
    rig.configure("dyndns2", DYN_URL)
    rig.record.provider_put("dyndns2")
    env = rig.record.envelope()
    assert env is not None and (env.token, env.user, env.server) == (DYN_PASS, DYN_USER, DYN_SERVER), env


def test_a_new_provider_drops_the_check_result(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    rig.record.check()
    assert rig.record.facts().checked is not None, "подготовка: проверка не сохранилась"
    rig.record.provider_put("duckdns")
    assert rig.record.facts().checked is None, "итог проверки прежнего провайдера показан как свежий"


def test_a_new_token_drops_the_check_result(rig):
    rig.configure("cloudflare", TOKEN)
    M.cf_routes(rig.http)
    rig.record.check()
    rig.record.token_put("DUMMY-other-token")
    assert rig.record.facts().checked is None, "итог проверки прежнего токена показан как итог нового"


# ── форма токена ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("bad", ["", "   ", "DUMMY with space", "DUMMY\nsecond-line", "DUMMY\ttab",
                                 "x" * (TOKEN_MAX + 1)],
                         ids=["empty", "blank", "space", "two-lines", "tab", "too-long"])
def test_a_token_out_of_shape_is_refused_and_stores_nothing(rig, bad):
    rig.configure("duckdns")
    with pytest.raises(RecordRefused) as e:
        rig.record.token_put(bad)
    assert e.value.why == "token_form"
    assert rig.record.facts().has_token is False


def test_a_token_of_the_largest_length_is_taken(rig):
    rig.configure("duckdns")
    rig.record.token_put("D" * TOKEN_MAX)
    assert rig.record.facts().has_token is True


def test_a_refused_token_keeps_the_previous_one(rig):
    rig.configure("cloudflare", TOKEN)
    with pytest.raises(RecordRefused):
        rig.record.token_put("DUMMY bad")
    env = rig.record.envelope()
    assert env is not None and env.token == TOKEN, "неудачный ввод стёр рабочий токен"


def test_dyndns2_splits_the_address_into_login_password_and_server(rig):
    """Сервер — схема и хост с портом, без пути: путь обновления добавляет провайдер."""
    rig.configure("dyndns2", DYN_URL)
    env = rig.record.envelope()
    assert env is not None and (env.user, env.token, env.server) == (DYN_USER, DYN_PASS, DYN_SERVER), env
    assert rig.record.facts().automatic is True


def test_dyndns2_decodes_the_login_and_password(rig):
    """Почта в логине и спецзнаки в пароле в адресе закодированы: провайдеру — раскодированные, иначе badauth."""
    rig.configure("dyndns2", "https://user%40mail.example.org:DUMMY%40p%2Fw%23rd@dyn.example.org/nic/update")
    env = rig.record.envelope()
    assert env is not None and (env.user, env.token) == ("user@mail.example.org", "DUMMY@p/w#rd"), env
    assert env.server == "https://dyn.example.org"


@pytest.mark.parametrize("bad", ["DUMMY-token", "http://login:DUMMY-pass@dyn.example.org/nic/update",
                                 "https://dyn.example.org/nic/update", "https://login@dyn.example.org/nic/update"],
                         ids=["bare-token", "plain-http", "no-login", "no-password"])
def test_dyndns2_refuses_anything_but_https_with_a_login_and_password(rig, bad):
    rig.configure("dyndns2")
    with pytest.raises(RecordRefused) as e:
        rig.record.token_put(bad)
    assert e.value.why == "token_form"
    assert rig.record.facts().has_token is False


def test_a_dyndns2_address_longer_than_the_limit_is_refused(rig):
    rig.configure("dyndns2")
    with pytest.raises(RecordRefused) as e:
        rig.record.token_put(f"https://{DYN_USER}:{'p' * TOKEN_MAX}@dyn.example.org/nic/update")
    assert e.value.why == "token_form"


# ── снимок и конверт ─────────────────────────────────────────────────────────
def test_facts_carry_no_secret(rig):
    rig.configure("cloudflare", TOKEN)
    assert TOKEN not in repr(rig.record.facts()), "токен в снимке экрана"
    rig.configure("dyndns2", DYN_URL)
    text = repr(rig.record.facts())
    assert DYN_PASS not in text and DYN_URL not in text, "пароль DynDNS2 в снимке экрана"


def test_facts_write_nothing(rig):
    rig.configure("cloudflare", TOKEN)
    before = rig.changes()
    rig.record.facts()
    rig.record.provider()
    rig.record.name()
    rig.record.envelope()
    assert rig.changes() == before, "чтение настройки пишет в базу"


def test_the_envelope_carries_the_token_and_the_name(rig):
    """Процесс открытия на резерве меняет запись по конверту: без токена и имени он её не сменит."""
    rig.configure("cloudflare", TOKEN)
    assert rig.record.envelope() == DnsConf(provider="cloudflare", name=NAME, token=TOKEN, user="", server="")


def test_no_envelope_without_a_record(rig):
    rig.configure("cloudflare", TOKEN)
    rig.address_host(OWN)
    assert rig.record.envelope() is None, "конверт без имени: резерву не на что указать запись"


def test_the_setting_survives_a_restart(rig):
    rig.configure("dyndns2", DYN_URL)
    rig.rebuilt()
    env = rig.record.envelope()
    assert rig.record.provider() == "dyndns2"
    assert env is not None and (env.user, env.token, env.server) == (DYN_USER, DYN_PASS, DYN_SERVER)


def test_unpairing_keeps_the_setting(rig):
    """Удаление пары настройку не стирает: с ней сразу собирается новая пара."""
    rig.configure("cloudflare", TOKEN)
    with rig.kernel.tx(immediate=True, owner="reserve") as cur:
        rig.engine.clear_pair(cur)
    facts = rig.record.facts()
    assert (facts.provider, facts.has_token) == ("cloudflare", True), "удаление пары стёрло провайдера и токен"


# ── событие автомату — той же фиксацией ──────────────────────────────────────
def test_the_provider_reaches_the_automaton(rig):
    rig.record.provider_put("cloudflare")
    assert "button:dns_set_provider" in rig.record_events(), "автомат не узнал о смене провайдера"
    if rig.toy:
        assert ProviderSet(provider="cloudflare") in [e.body for e in rig.toy_log]


def test_the_token_reaches_the_automaton_without_the_token(rig):
    rig.configure("dyndns2", DYN_URL)
    assert "button:dns_set_token" in rig.record_events(), "автомат не узнал о новом токене"
    if rig.toy:
        bodies = [e.body for e in rig.toy_log if e.kind == "button:dns_set_token"]
        assert bodies == [TokenSet(has_login=True)], bodies
        assert DYN_PASS not in repr(rig.toy_log), "токен в теле события автомату"


def test_a_rolled_back_transition_leaves_the_provider_as_it_was(rig):
    """Ключ настройки пишется в транзакции перехода: откат перехода снимает и ключ, и событие."""
    rig.configure("cloudflare", TOKEN)
    seen = len(rig.record_events())
    with rig.failing_transition():
        with pytest.raises(Exception):
            rig.record.provider_put("duckdns")
    facts = rig.record.facts()
    assert (facts.provider, facts.has_token) == ("cloudflare", True), "ключ записан мимо отката перехода"
    assert len(rig.record_events()) == seen, "событие автомату пережило откат"


def test_a_rolled_back_transition_leaves_the_token_as_it_was(rig):
    rig.configure("cloudflare", TOKEN)
    seen = len(rig.record_events())
    with rig.failing_transition():
        with pytest.raises(Exception):
            rig.record.token_put("DUMMY-other-token")
    env = rig.record.envelope()
    assert env is not None and env.token == TOKEN, "токен записан мимо отката перехода"
    assert len(rig.record_events()) == seen


# ── посреди шага записи хода ─────────────────────────────────────────────────
def _in_step(rig):
    rig.enter_step()
    view = rig.record_view()
    assert (view.state, view.step) == ("out", "set"), f"стенд не ввёл автомат в шаг записи: {view}"


def test_the_provider_is_refused_in_the_middle_of_a_record_step(rig):
    rig.configure("cloudflare", TOKEN)
    _in_step(rig)
    with pytest.raises(RecordRefused) as e:
        rig.record.provider_put("duckdns")
    assert e.value.why == "busy"
    facts = rig.record.facts()
    assert (facts.provider, facts.has_token) == ("cloudflare", True), "посреди шага записи сменён провайдер"


def test_the_token_is_refused_in_the_middle_of_a_record_step(rig):
    rig.configure("cloudflare", TOKEN)
    _in_step(rig)
    with pytest.raises(RecordRefused) as e:
        rig.record.token_put("DUMMY-other-token")
    assert e.value.why == "busy"
    env = rig.record.envelope()
    assert env is not None and env.token == TOKEN, "посреди шага записи сменён токен"
