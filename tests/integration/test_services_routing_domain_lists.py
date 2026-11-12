"""Сверка транзита (`_routing_apply`): какие списки доменов уходят держателю
конфига резолвера (`put_domain_lists`).

Текст конфига собирает core (у гостя — его процесс тем же сборщиком); сверка
отдаёт только «набор — домены»: общий список первым, затем личные — по
профилю с личным списком. Негодные домены отсеиваются здесь и молча: строки
личных списков приходят и с другой машины (реплика гостя, журнал резерва), а
core на негодный домен отказывает всей команде.

Цена ошибки: негодный домен, дошедший до core, — отказ всем спискам разом, и
у всех профилей списки резолвера застывают в прежнем виде (с тревогой
администратору на каждом такте); общий список не первым — порядок наборов в
строке домена меняется от сверки к сверке, и резолвер перезапускается без
нужды; личный список не под набором своего профиля — чужие домены уходят на
шлюз у другого человека.
"""
from __future__ import annotations

import pytest

from awgbot.infra import routing
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.integration


@pytest.fixture
def sent(fake_routing, monkeypatch):
    """Журнал списков, отданных сверкой; дальше — подмена фикстуры (текст
    конфига тем же сборщиком, что у core, в `fake_routing.conf`)."""
    out = []
    passed = routing.feeds.put_domain_lists

    def put(lists):
        out.append([(name, list(domains)) for name, domains in lists])
        return passed(lists)
    monkeypatch.setattr(routing.feeds, "put_domain_lists", put)
    return out


def _base(fake_routing, *lines):
    """Общий список — кэшем, как его оставляет скачивание списков."""
    from awgbot.common import config
    (config.DATA_DIR / "routing-tun_domains.lst").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_the_common_list_goes_first_and_personal_ones_under_their_profiles(services, make_active_client,
                                                                          fake_routing, sent):
    a = make_active_client(name="A", tg_id=8201)
    b = make_active_client(name="B", tg_id=8202)
    c = make_active_client(name="C", tg_id=8203)
    for x in (a, b, c):
        services.set_routing_allowed(x.id, True)
    services.db.add_routing_domain(c.id, "kino.ru")
    services.db.add_routing_domain(b.id, "lk.bank.ru")
    services.db.add_routing_domain(b.id, "gosuslugi.ru")
    _base(fake_routing, "nalog.ru", "gosuslugi.ru")
    sent.clear()
    services.reconcile_routing()
    assert sent == [[("vpn_base", ["gosuslugi.ru", "nalog.ru"]),
                     (routing.user_set(b.id), ["gosuslugi.ru", "lk.bank.ru"]),
                     (routing.user_set(c.id), ["kino.ru"])]], sent
    assert routing.user_set(a.id) not in {n for n, _ in sent[0]}, "профиль без личного списка получил свой набор"


def test_domains_out_of_shape_are_dropped_and_the_rest_still_arrive(services, make_active_client,
                                                                   fake_routing, sent):
    """Негодное в общем списке и в личном (строка пришла с другой машины) —
    отсеяно, остальные списки дошли целиком; конфиг резолвера без чужих
    директив, сверка без тревоги."""
    b = make_active_client(name="B", tg_id=8302)
    services.set_routing_allowed(b.id, True)
    services.db.add_routing_domain(b.id, "a.ru\naddress=/bank.ru/203.0.113.66")
    services.db.add_routing_domain(b.id, "lk.bank.ru/x")
    services.db.add_routing_domain(b.id, "evil#x.ru")
    services.db.add_routing_domain(b.id, "ok.ru")
    _base(fake_routing, "gosuslugi.ru", "a.ru/x", "my_host.ru", "localhost", "Nalog.RU.")
    sent.clear()
    services.reconcile_routing()
    assert sent == [[("vpn_base", ["gosuslugi.ru", "nalog.ru"]), (routing.user_set(b.id), ["ok.ru"])]], sent
    lines = [ln for ln in fake_routing.conf.split("\n") if ln and not ln.startswith("#")]
    assert lines == ["nftset=/gosuslugi.ru/4#inet#awg_bot_route#vpn_base",
                     "nftset=/nalog.ru/4#inet#awg_bot_route#vpn_base",
                     f"nftset=/ok.ru/4#inet#awg_bot_route#{routing.user_set(b.id)}"], fake_routing.conf
    assert services.routing_infra_alerts() == [], "негодный домен отказал всем спискам"
    assert eventkit.queued(services, ev.evt_regionalRouting_apply_failed) == [], "негодный домен отказал всем спискам"


def test_a_profile_whose_list_is_all_out_of_shape_still_has_its_empty_list(services, make_active_client,
                                                                           fake_routing, sent):
    """Личный список целиком негодный — набор профиля есть (сверка его
    создаёт), его список пуст: остальным это не мешает."""
    b = make_active_client(name="B", tg_id=8402)
    services.set_routing_allowed(b.id, True)
    services.db.add_routing_domain(b.id, "a.ru\nserver=203.0.113.53")
    sent.clear()
    services.reconcile_routing()
    assert sent == [[("vpn_base", ["gosuslugi.ru"]), (routing.user_set(b.id), [])]], sent
