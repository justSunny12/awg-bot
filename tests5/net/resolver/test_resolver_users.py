"""Резолвер пользователей: что выдаётся, свой ли он, решение администратора, адреса двойников окна переезда.

Цена ошибки: администратору предлагают перейти на свой резолвер, когда он уже на нём (или не предлагают
никогда); двойники переезда получают DNS, который умрёт со старым интерфейсом; отказ поставить резолвер на
адрес новой подсети не останавливает рождение двойников — и у них нет DNS; финал переезда оставляет
пользователям старый адрес; «не узнать» поставлен ли резолвер становится «не поставлен».
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.resolver import model as resolver_model
from awgbot.agent.resolver.model import Dns
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from tests5.kit import FakeHost

from . import _make
from ._make import MAIN, MOVING, OWN, TWIN


def _why(e) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


# ── что выдаётся ─────────────────────────────────────────────────────────────

def test_users_says_what_is_given_the_own_address_mode_and_decision(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(installed=True, listen=(OWN,), active=True))
    got = _make.resolver_stand(tmp_path, host=host).api.users()
    assert (got.dns1, got.dns2, got.own) == ("1.1.1.1", "1.0.0.1", OWN), "свой адрес — не первый адрес подсети"
    assert (got.mode, got.decision) == ("public", "none")
    assert (got.installed, got.listen, got.active) == (True, [OWN], True)


def test_both_own_addresses_are_the_private_mode(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    got = _make.resolver_stand(tmp_path, host=host, settings=_make.private()).api.users()
    assert got.mode == "private"


def test_a_refused_users_state_is_not_known_not_absent(tmp_path):
    host = FakeHost().refuse("dns.users_state", "failed", why="read")
    got = _make.resolver_stand(tmp_path, host=host).api.users()
    assert (got.installed, got.listen, got.active) == (None, None, None), "«не узнать» стало «не поставлен»"
    assert got.dns1 == "1.1.1.1", "отказ службы хоста стёр выдаваемые адреса"


# ── решение администратора ───────────────────────────────────────────────────

def test_the_offer_is_due_only_for_a_public_address_without_a_decision(tmp_path):
    st = _make.resolver_stand(tmp_path)
    assert st.api.offer_due() is True
    st.api.decision_put("dismissed")
    assert st.api.offer_due() is False, "предложение после «не предлагать»"
    assert _make.resolver_stand(tmp_path / "p", settings=_make.private()).api.offer_due() is False, \
        "переход предложен, хотя адреса уже свои"


def test_the_decision_is_read_back(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    st = _make.resolver_stand(tmp_path, host=host)
    st.api.decision_put("pending")
    assert st.api.users().decision == "pending"
    assert st.fakehost.ops().count("dns.users_install") == 0, "запись решения поставила резолвер"


def test_twins_get_the_own_resolver_when_already_private_or_decided(tmp_path):
    """Кому резолвер нужен, видно по началу окна переезда: адрес двойников — или `None`."""
    def start(name: str, *, decided: bool = False, **settings: object) -> object:
        host = FakeHost().answer("dns.users_state", _make.users_dns())
        _make.started(host, "dns.users_listen_add")
        _make.job_done(host, "added")
        st = _make.resolver_stand(tmp_path / name, host=host, moving=True, **settings)
        if decided:
            st.api.decision_put("pending")
        return st.api.moving_start(MOVING)

    assert start("a") is None, "публичные адреса без решения — двойникам назначен свой резолвер"
    assert start("b", settings=_make.private()) == TWIN, "выдаваемый адрес уже свой, а двойникам остался прежний"
    assert start("c", decided=True) == TWIN, "решение «перейти» не даёт двойникам свой резолвер"


# ── адреса для конфигов ──────────────────────────────────────────────────────

def test_dns_for_the_main_interface_are_the_given_addresses(tmp_path):
    st = _make.resolver_stand(tmp_path, moving=True)
    assert st.api.dns_for(MAIN) == Dns(dns1="1.1.1.1", dns2="1.0.0.1")
    assert st.api.dns_for(MOVING) == Dns(dns1="1.1.1.1", dns2="1.0.0.1"), \
        "двойникам без своего резолвера — не выдаваемые"


def test_dns_for_twins_is_their_resolver_in_both_fields_once_assigned(tmp_path):
    st = _make.resolver_stand(tmp_path, moving=True, settings=_make.private(**{"app.awg.migration_dns": TWIN}))
    assert st.api.dns_for(MOVING) == Dns(dns1=TWIN, dns2=TWIN), "двойнику — не резолвер новой подсети в оба поля"
    assert st.api.dns_for(MAIN) == Dns(dns1=OWN, dns2=OWN)


def test_an_empty_second_address_is_none_and_does_not_make_the_own_resolver_public(tmp_path):
    """Второй адрес может остаться пустым (запись первого не прошла, а второго до правки не было): ответ провода
    называет это `None`, а не пустым адресом. Выдаётся один свой адрес — резолвер свой: за ним следят, перейти на него
    не предлагают, двойники переезда получают свой адрес, а не прежней подсети."""
    st = _make.resolver_stand(tmp_path, settings={"app.client_config.dns1": OWN, "app.client_config.dns2": ""})
    assert st.api.dns_for(MAIN) == Dns(dns1=OWN, dns2=None)
    got = st.api.users()
    assert (got.dns1, got.dns2, got.mode) == (OWN, None, "private"), "пустое второе поле сделало свой резолвер публичным"
    assert st.api.offer_due() is False, "предложено перейти на резолвер, который уже выдаётся"
    assert resolver_model.DNS2.limits.form == "ip_or_empty"
    assert st.built.setting_checks["app.client_config.dns2"]("") == "", "пустой второй адрес отвергнут проверкой"


# ── окно переезда ────────────────────────────────────────────────────────────

def test_moving_start_listens_on_the_new_address_before_it_is_written_for_twins(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    _make.started(host, "dns.users_listen_add")
    _make.job_done(host, "added")
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings=_make.private())
    assert st.api.moving_start(MOVING) == TWIN
    assert host.calls_of("dns.users_listen_add") == [{"addr": TWIN}]
    assert st.conf.get(resolver_model.MOVING_DNS) == TWIN, "адрес двойников не записан"


def test_moving_start_gives_the_twins_their_own_address_when_the_second_one_is_empty(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    _make.started(host, "dns.users_listen_add")
    _make.job_done(host, "added")
    st = _make.resolver_stand(tmp_path, host=host, moving=True,
                              settings={"app.client_config.dns1": OWN, "app.client_config.dns2": ""})
    assert st.api.moving_start(MOVING) == TWIN and st.conf.get(resolver_model.MOVING_DNS) == TWIN


@pytest.mark.parametrize("pair", [(OWN, "1.1.1.1"), ("1.1.1.1", OWN), ("1.1.1.1", "")])
def test_a_public_address_among_the_given_is_the_public_mode(tmp_path, pair):
    st = _make.resolver_stand(tmp_path, settings=dict(zip(("app.client_config.dns1", "app.client_config.dns2"), pair)))
    assert st.api.users().mode == "public"


def test_moving_start_installs_the_resolver_when_it_is_not_there(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(installed=False, listen=()))
    _make.started(host, "dns.users_install")
    _make.job_done(host, "installed")
    st = _make.resolver_stand(tmp_path, host=host, moving=True)
    st.api.decision_put("pending")
    assert st.api.moving_start(MOVING) == TWIN
    assert host.calls_of("dns.users_install") == [{"addr": TWIN}]


def test_moving_start_without_need_listens_on_the_window_address_and_writes_no_setting(tmp_path):
    """Переезд без своего DNS, а резолвер стоит: адрес окна слушается (резолверу администратора после финала нужен
    адрес на живом интерфейсе), двойникам он не выдаётся."""
    st = _make.resolver_stand(tmp_path, moving=True)
    assert st.api.moving_start(MOVING) is None
    assert st.fakehost.calls_of("dns.users_listen_add") == [{"addr": TWIN}]
    assert st.conf.get(resolver_model.MOVING_DNS) == "", "адрес окна записан двойникам без нужды"


OFF = "evt_dns_system_dnsmasq_disabled"


@pytest.mark.parametrize("warns, said", [(("dnsmasq_disabled",), 1), ((), 0)], ids=["disabled", "plain"])
def test_the_system_dnsmasq_disabled_by_the_script_is_said_to_the_administrator_once(tmp_path, warns, said):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    _make.started(host, "dns.users_listen_add")
    _make.job_done(host, "added", warns=warns)
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings=_make.private())
    assert st.api.moving_start(MOVING) == TWIN
    assert [e.kind for e in st.events.of(OFF)] == [OFF] * said, st.events.kinds()


def test_the_warning_of_an_install_and_of_a_drop_is_said_too(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(installed=False, listen=()))
    _make.started(host, "dns.users_install")
    _make.job_done(host, "installed", warns=("dnsmasq_disabled",))
    st = _make.resolver_stand(tmp_path, host=host, moving=True)
    st.api.decision_put("pending")
    st.api.moving_start(MOVING)
    assert len(st.events.of(OFF)) == 1, st.events.kinds()


def test_the_warning_of_dropping_the_old_address_is_said_once(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(listen=(OWN, TWIN)))
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    _make.started(host, "dns.users_listen_drop")
    _make.job_done(host, "removed", warns=("dnsmasq_disabled",))
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings={"app.awg.migration_dns": TWIN})
    assert st.api.moving_promote(MAIN) == TWIN
    assert len(st.events.of(OFF)) == 1, st.events.kinds()


def test_the_warning_of_listening_on_the_window_address_is_said_once(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    _make.started(host, "dns.users_listen_add")
    _make.job_done(host, "added", warns=("dnsmasq_disabled",))
    st = _make.resolver_stand(tmp_path, host=host, moving=True)
    assert st.api.moving_start(MOVING) is None
    assert len(st.events.of(OFF)) == 1, st.events.kinds()


def test_a_refused_moving_start_stops_the_twins_and_writes_no_address(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns())
    _make.started(host, "dns.users_listen_add")
    _make.job_done(host, end="refused", why="dnsmasq_test")
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings=_make.private())
    with pytest.raises(ApiError) as e:
        st.api.moving_start(MOVING)
    assert _why(e) == ("failed", resolver_model.SCRIPT), "рождение двойников с мёртвым DNS не остановлено"
    assert st.conf.get(resolver_model.MOVING_DNS) == "", "адрес мёртвого резолвера записан двойникам"


def test_moving_promote_switches_both_fields_drops_the_old_address_wipes_the_decision_and_pulls_the_admin(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(listen=(OWN, TWIN)))
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    _make.started(host, "dns.users_listen_drop")
    _make.job_done(host, "removed")
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings={"app.awg.migration_dns": TWIN})
    st.api.decision_put("pending")
    assert st.api.moving_promote(MAIN) == TWIN
    assert (st.conf.get(resolver_model.DNS1), st.conf.get(resolver_model.DNS2)) == (TWIN, TWIN), \
        "пользователям остался старый адрес"
    assert host.calls_of("dns.users_listen_drop") == [{"addr": OWN}], "адрес старой подсети не снят с резолвера"
    got = st.api.users()
    assert (got.mode, got.decision) == ("private", "none"), "после финала адреса не свои или решение не стёрто"
    assert st.api.offer_due() is False
    assert host.calls_of("dns.admin_ensure"), "резолвер администратора не подтянут к новому адресу"


def test_a_repeated_moving_promote_drops_the_old_address_and_pulls_the_admin_without_touching_settings(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(listen=(OWN, TWIN)))
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    _make.started(host, "dns.users_listen_drop")
    _make.job_done(host, "removed")
    st = _make.resolver_stand(tmp_path, host=host, moving=True)
    assert st.api.moving_promote(MAIN) is None
    assert st.conf.get(resolver_model.DNS1) == "1.1.1.1", "повтор переписал выдаваемые адреса"
    assert host.calls_of("dns.users_listen_drop") == [{"addr": OWN}], "повтор не снял адрес прежнего"
    assert host.calls_of("dns.admin_ensure"), "повтор не подтянул резолвер администратора"


def _promote_host(*, state_refused: bool = False) -> FakeHost:
    host = FakeHost()
    if state_refused:
        host.refuse("dns.users_state", "failed", why="read")
    else:
        host.answer("dns.users_state", _make.users_dns(listen=(OWN, TWIN)))
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    _make.started(host, "dns.users_listen_drop")
    return host


def test_an_unread_listen_list_on_moving_promote_refuses_after_switching_and_pulling_the_admin(tmp_path):
    """«Не узнать», слушается ли прежний адрес, — не «снят»: отказ наверх, переезд держит прежний интерфейс до
    повтора. Выдаваемые адреса к этому мигу переписаны — резолвер администратора подтягивается и при отказе."""
    host = _promote_host(state_refused=True)
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings={"app.awg.migration_dns": TWIN})
    with pytest.raises(HostRefused):
        st.api.moving_promote(MAIN)
    assert st.conf.get(resolver_model.DNS1) == TWIN, "отказ чтения слушателей откатил выдаваемые адреса"
    # второе чтение слушателей — подтяжка резолвера администратора (она сама откажет на том же чтении)
    assert host.ops().count("dns.users_state") == 2, "при отказе снятия резолвер администратора не подтягивался"


def test_a_refused_drop_on_moving_promote_refuses_after_pulling_the_admin(tmp_path):
    host = _promote_host()
    _make.job_done(host, end="refused", why="dnsmasq_test")
    st = _make.resolver_stand(tmp_path, host=host, moving=True)
    with pytest.raises(ApiError) as e:
        st.api.moving_promote(MAIN)
    assert _why(e) == ("failed", resolver_model.SCRIPT), "отказ снятия прежнего адреса проглочен"
    assert host.calls_of("dns.admin_ensure"), "при отказе снятия резолвер администратора не подтянут"


def test_a_drop_not_started_on_moving_promote_refuses(tmp_path):
    host = _promote_host()
    host.reset("dns.users_listen_drop").refuse("dns.users_listen_drop", "busy", why="job")
    st = _make.resolver_stand(tmp_path, host=host, moving=True)
    with pytest.raises(HostRefused):
        st.api.moving_promote(MAIN)
    assert host.calls_of("dns.admin_ensure")


def test_the_last_address_on_moving_promote_is_an_answer_not_a_refusal(tmp_path):
    """Последний адрес служба хоста не снимает никогда: повтор шёл бы вечно, а прежний интерфейс не снимался бы."""
    host = _promote_host()
    _make.job_done(host, end="refused", why="last_addr")
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings={"app.awg.migration_dns": TWIN})
    assert st.api.moving_promote(MAIN) == TWIN, "отказ «последний адрес» стал отказом шага"
    assert host.calls_of("dns.users_listen_drop") == [{"addr": OWN}]
    assert host.calls_of("dns.admin_ensure")


def test_the_admin_upstream_is_the_main_address_when_it_is_listened(tmp_path):
    """Апстрим резолвера администратора — адрес в подсети основного, а не первый слушаемый: первый мог
    умереть с прежним интерфейсом."""
    host = FakeHost().answer("dns.users_state", _make.users_dns(listen=(TWIN, OWN)))
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings={"app.awg.migration_dns": TWIN})
    st.api.moving_promote(MOVING)
    got = host.calls_of("dns.admin_ensure")
    assert got and list(got[-1].values())[0] == OWN, got




def test_moving_promote_clears_the_address_for_twins(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(listen=(OWN, TWIN)))
    host.answer("dns.admin_state", _make.admin_dns())
    host.answer("dns.admin_ensure", Ran(end="ok", how="done"))
    _make.started(host, "dns.users_listen_drop")
    _make.job_done(host, "removed")
    st = _make.resolver_stand(tmp_path, host=host, moving=True, settings={"app.awg.migration_dns": TWIN})
    st.api.moving_promote(MAIN)
    assert st.conf.get(resolver_model.MOVING_DNS) == "", "после финала окна адрес двойников всё ещё записан"


def test_moving_start_without_need_and_without_the_resolver_installs_nothing(tmp_path):
    host = FakeHost().answer("dns.users_state", _make.users_dns(installed=False))
    st = _make.resolver_stand(tmp_path, host=host, moving=True)
    assert st.api.moving_start(MOVING) is None
    assert host.calls_of("dns.users_install") == [] and host.calls_of("dns.users_listen_add") == []


def test_moving_start_without_need_clears_the_address_of_a_cancelled_window(tmp_path):
    """Свой DNS → включение → отмена → администратор выбрал публичный → снова включение: адрес двойников прошлого
    окна не выдаётся двойникам и не переписывает выбор на финале."""
    st = _make.resolver_stand(tmp_path, moving=True, settings={"app.awg.migration_dns": TWIN})
    assert st.api.moving_start(MOVING) is None
    assert st.conf.get(resolver_model.MOVING_DNS) == "", "устаревший адрес двойников остался"
    _make.started(st.fakehost, "dns.users_listen_drop")       # адрес основного — единственный слушаемый
    _make.job_done(st.fakehost, end="refused", why="last_addr")
    assert st.api.moving_promote(MAIN) is None and st.conf.get(resolver_model.DNS1) == "1.1.1.1"


def test_moving_start_on_a_host_with_only_the_intercept_installs_nothing(tmp_path):
    """Транзит без своего резолвера: экземпляр слушает только адрес перехвата, файла резолвера пользователей нет —
    служба хоста отвечает «не установлен», и переезд при публичном DNS не ставит резолвер на адрес окна."""
    st = _make.resolver_stand(tmp_path, moving=True)
    st.fakehost.reset("dns.users_state").answer("dns.users_state", _make.users_dns(installed=False, listen=()))
    assert st.api.moving_start(MOVING) is None
    assert st.fakehost.calls_of("dns.users_listen_add") == [] and st.fakehost.calls_of("dns.users_install") == []
