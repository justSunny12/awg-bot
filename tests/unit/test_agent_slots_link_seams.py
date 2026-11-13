"""Стыки модулей слотов сервера (линк, пометка, смена ключей, адреса в туннеле,
VPN-транзит, бот шлюза) с прежним слоем: шаги порта `Hooks` над подменами на
экземпляре `services`, память процесса при второй сборке агента, отказы операций
договора против ответов прежних методов, гостевой экземпляр.

Цена ошибки: подмена прежнего слоя не доходит до тела — сборки и тесты, которые
подставляют скрипт линка, ключ линка или токен бота, исполняют настоящий шаг; прежний
метод, ушедший в порт и обратно, — рекурсия на первом нажатии; память отказа пинга
или чтения I1, начатая заново, — спиннер карточки на каждом открытии и exec каждый
такт; возврат ключей на старте второй раз — прежние ключи поверх уже согласованных;
прежний метод, начавший отвечать причиной договора вместо прежнего ответа, — экран
по несуществующему слоту падает вместо тихого «ничего»; гостевой экземпляр без
модулей — его экраны слотов и РФ-доступа падают на резервном сервере.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots import model as m
from awgbot.agent.slots.link import _neighbors
from awgbot.common import config
from awgbot.proto.errors import ApiError
from tests.slotslinkstand import Stand

pytestmark = pytest.mark.unit

TOKEN_A = "222222222:DUMMY-token-of-gateway-bot-a"
TOKEN_B = "333333333:DUMMY-token-of-gateway-bot-b"


class _Reentered(BaseException):
    """Прежний метод вызван снова изнутри себя (широкий `except Exception` тела его не глотает)."""


@pytest.fixture()
def slot(services, make_active_client):
    admin = make_active_client(name="A", tg_id=config.ADMIN_ID, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    return services.db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)


# ── шаги порта Hooks — подмены прежнего слоя ─────────────────────────────────

def _hooks(gw):
    """Шаг порта → (имя у прежнего слоя, аргументы шага, как их получает прежний метод)."""
    return {
        "run_link_script": ("_run_link_script", ("--status", {"LINK_IF": "awglink"}), None),
        "link_privkey": ("_link_privkey", (gw,), None),
        "link_units_stale": ("_link_units_stale", (), None),
        "firewall_refresh": ("_gw_firewall_refresh", (), None),
        "ensure_gateway_policy": ("_ensure_gateway_policy", (), None),
        "slot_env": ("_slot_env", (gw,), None),
        "lan_env": ("_lan_env", (gw,), None),
        "rt_slots": ("rt_slots", (), None),
        "active_gateway": ("active_gateway", (), None),
        "gateway_first_slot": ("gateway_first_slot", (), None),
        "gateway_next_slot": ("gateway_next_slot", (), None),
        "gateway_switch": ("gateway_switch", ((1,), {"manual": True, "wait": False}), "kw"),
        "gw_slot": ("_gw_slot", (1,), None),
        "gw_name": ("_gw_name", (gw,), None),
        "gw_display": ("_gw_display", (gw,), None),
        "gw_link": ("_gw_link", (gw,), None),
        "gw_ping_forget": ("_gw_ping_forget", (1,), None),
        "gw_display_h": ("_gw_display_h", (gw,), None),
        "gateway_ping": ("gateway_ping", (1,), None),
        "gateway_external_ip": ("gateway_external_ip", (1,), None),
        "gateway_ping_cached": ("gateway_ping_cached", (1,), None),
        "gateway_ping_failed_recently": ("gateway_ping_failed_recently", (1,), None),
        "gateway_states": ("gateway_states", (), None),
        "drift_pending": ("_gw_drift_pending", (gw, []), None),
        "drift_note": ("_gw_drift_note", (gw,), None),
        "drift_text": ("_gw_drift_text", (gw, [], []), None),
        "drift_admin_lines": ("_gw_admin_drift_lines", (gw,), None),
        "backup_event": ("_backup_event", (1, "remove"), None),
        "gateway_rekey": ("gateway_rekey", (1,), None),
        "gateway_rekey_active": ("gateway_rekey_active", (1,), None),
        "gateway_rekey_abort": ("gateway_rekey_abort", (gw,), None),
        "gateway_rekey_stage": ("gateway_rekey_stage", ((1,), {"auto": "i1"}), "kw"),
        "gateway_rekey_next_body": ("gateway_rekey_next_body", ((1,), {"stage": True}), "kw"),
        "rekey_run": ("_rekey_run", (gw, "--rekey-stage", "DUMMY-I1"), None),
        "gateway_i1_line": ("gateway_i1_line", (1,), None),
        "gateway_link_i1": ("gateway_link_i1", (gw,), None),
        "lan_off": ("lan_off", (gw,), None),
        "lan_space_problem": ("lan_space_problem", (), None),
        "lan_twins": ("lan_twins", (gw,), None),
        "lan_space_card": ("lan_space_card", (gw,), None),
        "lan_map_ensure": ("lan_map_ensure", (), None),
        "gateway_resolver_addr": ("gateway_resolver_addr", (gw,), None),
        "gateway_peer_nets": ("gateway_peer_nets", (1,), None),
        "gateway_transit_slots": ("gateway_transit_slots", (), None),
        "gw_bot_token": ("gw_bot_token", (1,), None),
        "gw_token_env_info": ("gw_token_env_info", (1,), None),
        "set_gw_bot_token": ("set_gw_bot_token", (TOKEN_A, 1), None),
        "forget_gw_bot_token": ("forget_gw_bot_token", (1,), None),
        "gw_bot_identity": ("gw_bot_identity", (1,), None),
    }


# шаги, у которых нет вызываемого прежнего метода: значение класса, реестр ключей и класс отказа
# фасада маршрутизации
_NOT_A_METHOD = {"switch_wait", "slot_keys_forget", "routing_error"}


def _args(spec):
    args, mode = spec[1], spec[2]
    return (args[0], args[1]) if mode == "kw" else (args, {})


def test_the_hook_table_covers_every_step_of_the_port():
    """Перечень шагов ниже — весь порт: новый шаг без проверки стыка сюда не пройдёт."""
    steps = {n for n in vars(_neighbors.Hooks) if not n.startswith("_")}
    assert steps == set(_hooks(None)) | _NOT_A_METHOD


def test_all_six_modules_share_one_port(services):
    """Подмена видна каждому пакету модуля одинаково: порт у шести исполнителей один."""
    a = services.agent
    assert a.mark.p is a.link.p and a.rekey.p is a.link.p and a.lanmap.p is a.link.p
    assert a.gwpeers.p is a.link.p and a.token.p is a.link.p


@pytest.mark.parametrize("hook", sorted(_hooks(None)))
def test_a_patch_on_services_reaches_the_module_port(services, slot, monkeypatch, hook):
    """Подмена прежнего метода на экземпляре — то, что получает тело через порт, и в
    прежней форме вызова (позиционные и именованные аргументы те же)."""
    spec = _hooks(slot)[hook]
    args, kw = _args(spec)
    seen = []
    sentinel = object()

    def patched(*a, **k):
        seen.append((a, k))
        return sentinel
    monkeypatch.setattr(services, spec[0], patched)
    got = getattr(services.agent.link.p.h, hook)(*args, **kw)
    assert seen == [(tuple(args), kw)], f"{hook}: прежний метод {spec[0]} получил {seen}"
    if hook not in ("run_link_script", "firewall_refresh", "ensure_gateway_policy", "gw_ping_forget",
                    "backup_event", "gateway_rekey_abort", "set_gw_bot_token", "forget_gw_bot_token"):
        assert got is sentinel, f"{hook}: ответ подмены не дошёл до тела"


def test_the_switch_wait_is_read_from_the_instance_at_call_time(services, monkeypatch):
    monkeypatch.setattr(services, "SWITCH_WAIT_S", 0.25)
    assert services.agent.link.p.h.switch_wait() == 0.25


def test_the_slot_keys_step_forgets_the_slot_keys_of_the_registry(services, slot):
    """Ключи «со слотом» реестра снимаются, ключи другого слота — нет."""
    k1, k2 = services._gw_slot_key(services._REKEY_KEY, 1), services._gw_slot_key(services._REKEY_KEY, 2)
    services.db.set_state(k1, '{"state": "staged"}')
    services.db.set_state(k2, '{"state": "staged"}')
    services.agent.link.p.h.slot_keys_forget(1)
    assert services.db.get_state(k1) in (None, "") and services.db.get_state(k2) == '{"state": "staged"}'


@pytest.mark.parametrize("hook", sorted(_hooks(None)))
def test_the_previous_method_without_a_patch_does_not_come_back_to_itself(services, slot, monkeypatch, hook):
    """Прежний метод без подмены идёт в тело модуля, а не обратно через порт в себя."""
    spec = _hooks(slot)[hook]
    args, kw = _args(spec)
    original = getattr(services, spec[0])
    entered = []

    def counted(*a, **k):
        entered.append(1)
        if len(entered) > 1:
            raise _Reentered(spec[0])
        return original(*a, **k)
    monkeypatch.setattr(services, spec[0], counted)
    try:
        getattr(services, spec[0])(*args, **kw)
    except Exception:                                    # noqa: BLE001 — отказ хоста стенда не о стыке
        pass
    assert entered == [1], f"{spec[0]}: прежний метод вызван снова изнутри себя"


def test_a_staged_rekey_goes_through_every_patched_step(services, slot, monkeypatch):
    """Стадия смены ключей операцией договора: скрипт линка, тело link_next — подменами
    прежнего слоя, по цепочке шагов модуля."""
    runs = []
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: runs.append(mode))
    monkeypatch.setattr(services, "gateway_rekey_next_body",
                        lambda slot_id, stage=False: {"id": "", "conf": "DUMMY", "fp": "fp1"})
    got = services.agent.rekey.rekey(1)
    assert got.rekey.stage == "staged" and runs == ["--rekey-stage"]


def test_a_patched_token_of_another_slot_is_taken(services, slot, monkeypatch):
    """Токен бота другого слота — по подменённому прежнему методу: отказ `bot/taken`."""
    pi2 = services.add_device(services.admin_client().id, "Pi2")
    services.db.gateway_add(pi2.device_id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)
    tokens = {2: TOKEN_B}
    monkeypatch.setattr(services, "gw_bot_token", lambda slot=None: tokens.get(slot or 1, ""))
    with pytest.raises(ApiError) as e:
        services.agent.token.bot_put(1, TOKEN_B)
    assert (e.value.data["why"], e.value.data["bot"]) == (m.BOT, "taken")


# ── память процесса при второй сборке агента ─────────────────────────────────

def _rebuild(services):
    first = services.agent
    services.__dict__.pop("agent")
    assert services.agent is not first, "агент не пересобрался — тест ничего не проверяет"


def test_a_failed_ping_is_remembered_across_a_second_build(services, slot):
    assert services.gateway_ping(1) is None                    # подставной пинг не отвечает
    assert services.gateway_ping_failed_recently(1) is True
    _rebuild(services)
    assert services.gateway_ping_failed_recently(1) is True, "отказ пинга забыт — карточка снова ждёт ping"


def test_a_failed_i1_read_is_remembered_across_a_second_build(services, slot, monkeypatch):
    from awgbot.infra import awg
    reads = []

    def refuse():
        reads.append(1)
        raise awg.AwgError("DUMMY-no-interface")
    monkeypatch.setattr(awg, "read_server_params", refuse)
    assert services.agent.rekey.client_i1(cached=True) == (False, "")
    _rebuild(services)
    assert services.agent.rekey.client_i1(cached=True) == (False, "")
    assert len(reads) == 1, "после второй сборки такт снова зовёт exec без выдержки"


def test_the_startup_revert_happens_once_per_process_across_a_second_build(services, slot, monkeypatch):
    runs = []
    monkeypatch.setattr(services, "_rekey_run", lambda gw, mode, i1="": runs.append(mode))
    key = services._gw_slot_key(services._REKEY_KEY, 1)
    services.db.set_state(key, '{"id": "r1", "state": "switched", "fp": "fp1"}')
    services.gateway_rekey_startup()
    assert runs == ["--rekey-revert"], "первый старт не вернул прежние ключи — тест ничего не проверяет"
    services.db.set_state(key, '{"id": "r2", "state": "switched", "fp": "fp2"}')
    _rebuild(services)
    services.gateway_rekey_startup()
    assert runs == ["--rekey-revert"], "возврат на старте второй раз за процесс"


# ── операции договора и прежние методы по несуществующему слоту ──────────────

def test_the_previous_methods_answer_a_missing_slot_as_before(services, slot):
    """Прежние методы: снятие — тихо «ничего», подпись и предпочтение — отказ словами
    прежнего класса, не причиной договора."""
    assert services.agent.mark.remove_slot(9) is None
    with pytest.raises(ServiceError) as label:
        services.agent.mark.set_label(9, "x")
    with pytest.raises(ServiceError) as prefer:
        services.gateway_set_preferred(9)
    with pytest.raises(ServiceError) as plain:
        services._gw_slot(9)
    assert str(label.value) == str(plain.value) == str(prefer.value), "слова отказа разошлись с прежними"
    assert not isinstance(label.value, ApiError) and not isinstance(prefer.value, ApiError)
    assert services.db.gateway(1).label == "" and services.db.gateway(1).preferred == 1


@pytest.mark.parametrize("op", ["remove", "label", "prefer", "rekey", "rekey_state", "bot_put"])
def test_a_contract_operation_on_a_missing_slot_says_no_slot(services, slot, op):
    a = services.agent
    calls = {"remove": lambda: a.mark.remove(9), "label": lambda: a.mark.label(9, "x"),
             "prefer": lambda: a.mark.prefer(9), "rekey": lambda: a.rekey.rekey(9),
             "rekey_state": lambda: a.rekey.rekey_state(9), "bot_put": lambda: a.token.bot_put(9, TOKEN_A)}
    with pytest.raises(ApiError) as e:
        calls[op]()
    assert e.value.data["why"] == m.NO_SLOT
    assert services.db.gateway(1) is not None


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "slots.db")
    yield s
    s.close()


def test_rekey_is_busy_while_the_slot_is_joining(st):
    st.slot(1)
    for state in ("waiting", "connected", "accepted", "closing"):
        st.w.joins[1] = {"state": state}
        with pytest.raises(ApiError) as e:
            st.rekey.rekey(1)
        assert e.value.data["why"] == m.JOINING, state
    st.w.joins[1] = {"state": "done"}
    assert st.rekey.rekey(1).rekey.stage == "staged"


def test_rekey_active_names_the_other_slot(st):
    """Смена ключей у другого слота — `rekey_active` с его номером: человек видит, чьего
    итога ждать; линк этого слота скриптом не тронут."""
    st.slot(1)
    st.slot(2)
    st.rekey.rekey(2)
    runs = len(st.w.calls_of("link"))
    with pytest.raises(ApiError) as e:
        st.rekey.rekey(1)
    assert (e.value.data["why"], e.value.data["slot"]) == (m.REKEY_ACTIVE, 2)
    assert len(st.w.calls_of("link")) == runs


def test_rekey_with_unreadable_new_keys_is_a_link_refusal_and_drops_them(st):
    st.slot(1)
    st.ports.h.gateway_rekey_next_body = lambda slot, *, stage: None
    with pytest.raises(ApiError) as e:
        st.rekey.rekey(1)
    assert e.value.data["why"] == m.LINK
    assert [c[1] for c in st.w.calls_of("link")] == ["--rekey-stage", "--rekey-drop"]
    assert st.rekey.rekey_state(1).stage == ""


def test_rekey_state_of_a_missing_slot_is_no_slot(st):
    st.slot(1)
    with pytest.raises(ApiError) as e:
        st.rekey.rekey_state(2)
    assert e.value.data["why"] == m.NO_SLOT


# ── гостевой экземпляр ───────────────────────────────────────────────────────

def test_the_guest_builds_routing_and_slots_and_answers_by_its_own_base(db, fake_awg, fake_routing, monkeypatch):
    from awgbot.domain.services import Services
    monkeypatch.setattr(config, "GUEST", True)
    guest = Services(db)
    a = guest.agent
    for name in ("routing", "link", "mark", "rekey", "lanmap", "gwpeers", "token"):
        assert getattr(a, name) is not None, f"гостевой экземпляр без модуля {name}"
    created = guest.create_client("G", 3, "year", 0)
    pi = guest.add_device(created.client_id, "Pi")
    db.gateway_add(pi.device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    assert [g.id for g in guest.db.gateways()] == [1]
    assert 1 in [s.id for s in a.link.list()], "слоты гостя — не из его базы"
    assert guest.gateway_first_slot().id == 1
    guest.db.add_routing_domain(created.client_id, "a.ru")
    assert guest.routing_domains(created.client_id) == ["a.ru"]
    assert a.routing.domains(created.client_id) == ["a.ru"]
