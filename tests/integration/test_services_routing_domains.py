"""Условная маршрутизация: личные списки доменов, проекция в dnsmasq (досев
набора при добавлении домена — test_services_routing_preseed.py).

Инфраструктура подменена фейком (fixture fake_routing) — проверяем, ЧТО именно
проецируется наружу, а не как выглядит вывод ipset.
"""
import pytest

from awgbot.common import config

from tests.integration._services_routing_common import _device, _routing_all, _srcset

pytestmark = pytest.mark.integration


# ── Личные списки доменов ────────────────────────────────────────────────────

def test_add_domains_normalizes_and_reports(services, make_active_client):
    c = make_active_client()
    res = services.routing_add_domains(
        c.id, "https://www.bank.com/login\nNETFLIX.com\nмусор_тут")
    assert res.added == ["bank.com", "netflix.com"]
    assert "мусор_тут" in dict(res.rejected)


def test_add_domain_twice_is_reported_not_duplicated(services, make_active_client):
    c = make_active_client()
    services.routing_add_domains(c.id, "bank.com")
    res = services.routing_add_domains(c.id, "bank.com")
    assert res.added == []
    assert dict(res.rejected)["bank.com"] == "уже в списке"
    assert services.routing_domains(c.id) == ["bank.com"]


def test_ru_domain_is_accepted(services, make_active_client):
    """.ru-домен в личном списке — основной случай, а не исключение.

    Список описывает то, чему нужен РОССИЙСКИЙ адрес, и туда добавляют ровно то,
    что не попало в базовый: региональный банк, магазин, госсервис."""
    c = make_active_client()
    res = services.routing_add_domains(c.id, "example.ru")
    assert res.added == ["example.ru"]


def test_denylist_blocks_own_infrastructure(services, make_active_client, monkeypatch):
    monkeypatch.setattr(config, "routing_denylist", lambda: ["vpn.example.org"])
    c = make_active_client()
    res = services.routing_add_domains(c.id, "mail.vpn.example.org good.com")
    assert res.added == ["good.com"]
    assert dict(res.rejected)["mail.vpn.example.org"] == "этот домен добавлять нельзя"


def test_limit_is_enforced(services, make_active_client, monkeypatch):
    from awgbot.common import settings
    monkeypatch.setattr(settings, "get",
                        lambda key, default=None: 2 if "user_domains_max" in key else default)
    c = make_active_client()
    res = services.routing_add_domains(c.id, "a.com b.com c.com d.com")
    assert res.added == ["a.com", "b.com"]
    assert res.over_limit == 2
    assert res.limit == 2


def test_remove_and_clear(services, make_active_client):
    c = make_active_client()
    services.routing_add_domains(c.id, "a.com b.com")
    assert services.routing_remove_domain(c.id, "a.com") is True
    assert services.routing_remove_domain(c.id, "a.com") is False
    assert services.routing_domains(c.id) == ["b.com"]
    assert services.routing_clear_domains(c.id) == 1
    assert services.routing_domains(c.id) == []


# ── Проекция в dnsmasq ───────────────────────────────────────────────────────

def test_dnsmasq_conf_uses_per_client_set(
        services, make_active_client, fake_routing):
    """Личный домен идёт в набор своего профиля, общий список — в общий набор:
    у других профилей личный домен мимо шлюза."""
    from awgbot.core.route.lists import set_ref
    from awgbot.infra import routing
    c = make_active_client()
    services.routing_add_domains(c.id, "bank.com")
    lines = [line for line in fake_routing.conf.splitlines() if line.startswith("nftset=")]
    assert f"nftset=/bank.com/{set_ref(routing.user_set(c.id))}" in lines, fake_routing.conf
    assert f"nftset=/gosuslugi.ru/{set_ref(routing.base_set())}" in lines, fake_routing.conf


def test_dnsmasq_not_rewritten_when_nothing_changed(
        services, make_active_client, fake_routing):
    """Дифф-скип: рестарт dnsmasq роняет кэш ВСЕМ пользователям, дёргать его на
    каждой плановой реконсиляции — портить резолвинг на ровном месте."""
    c = make_active_client()
    services.routing_add_domains(c.id, "bank.com")
    writes = fake_routing.conf_writes
    services.reconcile_routing()
    services.reconcile_routing()
    assert fake_routing.conf_writes == writes


def test_user_toggle_does_not_restart_the_resolver(
        services, make_active_client, fake_routing):
    """Нажатие тумблера не должно трогать конфиг dnsmasq.

    Его применение стоит РЕСТАРТА резолвера, а тот роняет кэш и на секунды
    лишает DNS всех пользователей разом — включая тех, кто ничего не переключал.
    Пока состав конфига зависел от того, у кого режим ВКЛЮЧЁН, каждое нажатие
    любым пользователем переписывало все ~600 строк и перезапускало dnsmasq.
    Снаружи это «включил режим — на минуту всё отвалилось», а для того, кто в
    этот момент резолвил имя, — отказ на ровном месте.

    Теперь конфиг держится на том, кому функция РАЗРЕШЕНА: это решение админа,
    а не пользователя, и меняется оно редко.
    """
    c = make_active_client()
    services.set_routing_allowed(c.id, True)
    _device(services, c)
    _routing_all(services, c.id, False)                 # выключил сам
    services.reconcile_routing()

    writes = fake_routing.conf_writes
    _routing_all(services, c.id, True)
    _routing_all(services, c.id, False)
    _routing_all(services, c.id, True)
    assert fake_routing.conf_writes == writes, "тумблер перезапустил резолвер"


def test_allowed_but_switched_off_profile_marks_nothing(
        services, make_active_client, fake_routing):
    """Прогретый набор назначений безопасен при выключенном тумблере.

    Разделение составов держится на том, что правило требует ОБОИХ совпадений:
    источник в наборе устройств И назначение в наборе назначений. У
    выключенного профиля его устройств нет ни в общем `rt_src`, ни в своём
    `rt_src_u<N>` — иначе прогрев набора назначений начал бы метить трафик
    тому, кто режим не включал.
    """
    from awgbot.infra import routing
    c = make_active_client()
    services.set_routing_allowed(c.id, True)
    _device(services, c)
    _routing_all(services, c.id, False)                 # выключил сам
    services.reconcile_routing()

    assert routing.base_set() in fake_routing.sets, \
        "набор назначений должен существовать и прогреваться заранее"
    assert not fake_routing.sets.get(routing.src_all()), \
        "устройства выключенного профиля в общем наборе устройств"
    services.routing_add_domains(c.id, "bank.com")             # личный список: свой набор прогревается тоже
    assert routing.user_set(c.id) in fake_routing.sets, "свой набор назначений не создан заранее"
    assert not fake_routing.sets.get(_srcset(c.id)), \
        "у выключенного профиля свой набор устройств обязан быть пуст"


# ── Выключатель функции против зонда ─────────────────────────────────────────


def test_hot_switch_off_wins_over_a_healthy_gateway(services, fake_routing, monkeypatch):
    """Реконсиляция и тик живости уже однажды разошлись во мнениях и спорили за
    рубильник: один снимал политику, другой немедленно возвращал. Условие «фича
    выключена» обязано перевешивать любой вердикт зонда."""
    from awgbot.common import settings
    fake_routing.probe = "ok"
    for _ in range(services._RT_UP_STREAK):
        services.routing_liveness_tick()
    assert fake_routing.marking is True

    real = settings.get_bool
    monkeypatch.setattr(settings, "get_bool",
                        lambda k, d=None: False if k == "app.routing.enabled"
                        else real(k, d))
    services.routing_liveness_tick()
    services.routing_liveness_tick()
    assert fake_routing.marking is False, "зонд пересилил выключенную фичу"
