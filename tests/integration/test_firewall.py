"""Файервол в потоке бота: реассерт set устройств админа в точках изменения и
разовое снятие старых ворот только при включённой таблице."""
import pytest

from awgbot.common import config
from awgbot.domain.services import ServiceError
from awgbot.infra import awg, nftguard
from awgbot.proto import events as ev, events_load
from tests import eventkit, eventto


def test_admin_device_creation_reconciles_the_admin_set(services, fake_awg, make_active_client):
    admin = make_active_client(name="Админ", tg_id=config.ADMIN_ID)
    services.ensure_admin_client()      # как служба на старте: агент знает профиль администратора
    dc = services.add_device(admin.id, "phone")
    assert fake_awg.fw_admin_ips == [dc.address]


def test_nonadmin_device_creation_does_not_touch_the_firewall(services, fake_awg, make_active_client):
    client = make_active_client(name="Клиент", tg_id=777)
    services.add_device(client.id, "phone")
    assert fake_awg.fw_admin_ips is None


def test_reconcile_collects_only_admin_addresses(services, fake_awg, make_active_client):
    admin = make_active_client(name="Админ", tg_id=config.ADMIN_ID)
    client = make_active_client(name="Клиент", tg_id=777)
    a1 = services.add_device(admin.id, "a1")
    services.add_device(client.id, "c1")
    a2 = services.add_device(admin.id, "a2")
    fake_awg.fw_admin_ips = None
    services.reconcile_ssh_access()
    assert fake_awg.fw_admin_ips == sorted([a1.address, a2.address])


def test_reconcile_runs_even_when_firewall_disabled(services, fake_awg, monkeypatch):
    """Решение «фильтр или только NAT» принимает nftguard, а не вызывающий:
    на хосте с выключенным файерволом таблица всё равно нужна — без неё у
    пользователей нет выхода наружу."""
    monkeypatch.setattr(nftguard, "enabled", lambda: False)
    services.reconcile_ssh_access()
    assert fake_awg.fw_calls == 1


def test_legacy_gate_retired_once_and_only_when_enabled(services, fake_awg, monkeypatch):
    calls = []
    monkeypatch.setattr(awg, "remove_legacy_ssh_gate", lambda: calls.append(1) or True)
    monkeypatch.setattr(nftguard, "enabled", lambda: False)
    services.retire_legacy_ssh_gate()
    assert calls == [], "без новой таблицы старые ворота не трогаем"
    monkeypatch.setattr(nftguard, "enabled", lambda: True)
    services.retire_legacy_ssh_gate()
    services.retire_legacy_ssh_gate()
    assert calls == [1], "снимаются один раз, метка в state"
    assert services.db.get_state("legacy_ssh_gate_removed") == "1"


# ── сервисный слой: включение, подтверждение, правка списка ──────────────────
# Единственная страховка от самозапирания жила без единого теста: экранные
# тесты подменяют эти методы целиком.

@pytest.fixture()
def fw(services, monkeypatch, tmp_path):
    """nftguard подменён на запись действий; настройки — в памяти."""
    from awgbot.common import settings
    store = {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}
    acts: list = []
    monkeypatch.setattr(settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: bool(store.get(k, d)))
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    monkeypatch.setattr(nftguard, "enabled", lambda: bool(store["app.firewall.enabled"]))
    monkeypatch.setattr(nftguard, "build_spec", lambda ips, **_kw: "SPEC")
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])
    monkeypatch.setattr(nftguard, "render", lambda spec: "TEXT")
    monkeypatch.setattr(nftguard, "_resolve", lambda name: [])       # имена списка — без сети
    # служба хоста — на уровне порта модуля: постановка без фильтра — снятие фильтра
    from awgbot.core.fw.model import HostPut, HostState
    from awgbot.domain.services import agentports_firewall
    monkeypatch.setattr(agentports_firewall._Core, "host_put", lambda self, spec: acts.append(
        ("apply", spec) if spec.filter else ("remove",)) or HostPut(changed=True, try_ended=False))
    monkeypatch.setattr(agentports_firewall._Core, "host_try", lambda self, spec, s: acts.append(("try", spec, s)))
    monkeypatch.setattr(agentports_firewall._Core, "host_try_end", lambda self: acts.append(("try_end",)) or False)
    monkeypatch.setattr(agentports_firewall._Core, "host_state", lambda self: HostState(
        table=True, accepted=True, in_file=True, nat=True, try_left=0))
    return store, acts


def test_enable_applies_at_once_without_a_timer(services, fw):
    """Из чата — сразу: чат от SSH не зависит, выключается той же кнопкой.
    Проверка входа со сроком осталась у CLI, где другого пути кроме терминала нет."""
    store, acts = fw
    store["app.firewall.ssh_allow"] = ["203.0.113.7"]
    assert services.firewall_enable() is None
    assert store["app.firewall.enabled"] is True
    assert [a[0] for a in acts] == ["apply"], "проверки входа из чата быть не должно"


def test_enable_without_addresses_is_refused(services, fw):
    """Фильтр без адресов открывает SSH всем и не фильтрует ничего — кнопки в
    разделе нет, а сервис не даёт включить и мимо кнопки."""
    store, acts = fw
    with pytest.raises(ServiceError, match="адрес"):
        services.firewall_enable()
    assert store["app.firewall.enabled"] is False and not acts


def test_enable_rolls_the_flag_back_when_the_table_is_refused(services, fw, monkeypatch):
    """Останься enabled=true при неприменённой таблице — следующий тик бота
    применил бы её сам, без человека."""
    store, acts = fw
    store["app.firewall.ssh_allow"] = ["203.0.113.7"]

    from awgbot.agent.firewall.ops import Refused
    from awgbot.domain.services import agentports_firewall

    def boom(self, spec):
        raise Refused("failed", "", "nft: синтаксис")
    monkeypatch.setattr(agentports_firewall._Core, "host_put", boom)
    with pytest.raises(ServiceError):
        services.firewall_enable()
    assert store["app.firewall.enabled"] is False


def test_confirm_button_without_a_check_sets_nothing_and_disable_keeps_nat(services, fw):
    """Проверки входа нет — кнопка «Подтвердить» (с номером или без) ничего не
    ставит и не пишет; выключение фильтра без идущей проверки — только снятие
    фильтра (форма с NAT), без снятия пробы."""
    store, acts = fw
    store["app.firewall.ssh_allow"] = ["203.0.113.7"]
    services.firewall_enable()
    acts.clear()
    for trial_id in (0, 1):
        done = services.firewall_trial_confirm(trial_id)
        assert done["confirmed"] is False and done["loud"] is False and done["text"] == "", done
    assert acts == [], "кнопка подтверждения без проверки что-то поставила"
    assert store == {"app.firewall.enabled": True, "app.firewall.ssh_allow": ["203.0.113.7"]}
    services.firewall_disable()
    assert [a[0] for a in acts] == ["remove"], "пробы нет — снимать нечего, остаётся NAT"
    assert store["app.firewall.enabled"] is False


def test_adding_an_address_never_starts_a_check(services, fw):
    """Добавление запереть не может — проверка входа на нём была бы пугалкой."""
    store, acts = fw
    store["app.firewall.enabled"] = True
    services.firewall_allow_add("203.0.113.7, home.example.org")
    assert store["app.firewall.ssh_allow"] == ["203.0.113.7", "home.example.org"]
    assert not any(a[0] == "try" for a in acts)
    # дедупликация и дописывание, а не затирание
    services.firewall_allow_add("203.0.113.7 198.51.100.9")
    assert store["app.firewall.ssh_allow"] == ["203.0.113.7", "home.example.org", "198.51.100.9"]


def test_removing_an_address_applies_at_once(services, fw):
    store, acts = fw
    store["app.firewall.enabled"] = True
    store["app.firewall.ssh_allow"] = ["203.0.113.7", "198.51.100.9"]
    acts.clear()
    left = services.firewall_allow_remove("203.0.113.7")
    assert left == ["198.51.100.9"]
    assert [a[0] for a in acts] == ["apply"]


def test_bad_address_is_refused_before_it_reaches_the_config(services, fw):
    store, acts = fw
    with pytest.raises(ServiceError):
        services.firewall_allow_add("мусор")
    with pytest.raises(ServiceError):
        services.firewall_allow_add("   ")
    assert store["app.firewall.ssh_allow"] == [] and acts == []


def test_ipv6_survives_the_whole_path(services, fw):
    """IPv6 принимается nftguard, значит обязан пережить и запись, и показ, и
    кнопку удаления: раньше он ломал упаковку callback_data, и раздел
    «Файервол» переставал открываться навсегда."""
    from awgbot.bot import keyboards as kb
    store, acts = fw
    store["app.firewall.enabled"] = True
    services.firewall_allow_add("2001:db8::1")
    assert store["app.firewall.ssh_allow"] == ["2001:db8::1"]
    markup = kb.settings_firewall({"raw_allow": ["2001:db8::1"], "enabled": True})
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert "➖ 2001:db8::1" in labels


# ── порт SSH из чата ─────────────────────────────────────────────────────────
# Порт живёт в conf и в sshd; сервис меняет оба и не оставляет их разными.

@pytest.fixture()
def sshd_fake(monkeypatch):
    from awgbot.infra import sshd
    st = {"busy": "", "fail": "", "set": []}
    monkeypatch.setattr(sshd, "port_busy", lambda p: st["busy"])

    def set_port(p):
        if st["fail"]:
            raise sshd.SshdError(st["fail"])
        st["set"].append(p)
        return [f"sshd слушает {p}"]
    monkeypatch.setattr(sshd, "set_port", set_port)
    return st


def test_port_change_writes_conf_first_and_then_moves_sshd(services, fw, sshd_fake, monkeypatch):
    from awgbot.common import settings
    store, _ = fw
    store["app.network.ssh_port"] = 22
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    assert services.ssh_port_change(2222) == 22
    assert store["app.network.ssh_port"] == 2222 and sshd_fake["set"] == [2222]


def test_port_change_restores_conf_when_sshd_refuses(services, fw, sshd_fake, monkeypatch):
    from awgbot.common import settings
    store, _ = fw
    store["app.network.ssh_port"] = 22
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    sshd_fake["fail"] = "sshd -t: Bad configuration option"
    with pytest.raises(ServiceError, match="Bad configuration"):
        services.ssh_port_change(2222)
    assert store["app.network.ssh_port"] == 22, "фильтр не должен ждать порт, на котором sshd нет"


def test_busy_and_same_port_are_refused_before_anything_changes(services, fw, sshd_fake, monkeypatch):
    from awgbot.common import settings
    store, _ = fw
    store["app.network.ssh_port"] = 22
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    sshd_fake["busy"] = 'tcp LISTEN 0.0.0.0:8443 users:(("nginx",pid=1,fd=6))'
    assert "nginx" in services.ssh_port_busy(8443)
    with pytest.raises(ServiceError, match="занят"):
        services.ssh_port_change(8443)
    sshd_fake["busy"] = ""
    with pytest.raises(ServiceError, match="текущий"):
        services.ssh_port_change(22)
    with pytest.raises(ServiceError, match="1 до 65535"):
        services.ssh_port_busy(0)
    assert store["app.network.ssh_port"] == 22 and not sshd_fake["set"]


# ── этап 2: владелец sshd_config и порт как факт на сервере ──────────────────

@pytest.fixture()
def sshd_owner_fake(monkeypatch):
    from awgbot.infra import sshd
    st = {"owner": sshd.SshdOwner(), "listening": [22]}
    monkeypatch.setattr(sshd, "owner", lambda: st["owner"])
    monkeypatch.setattr(sshd, "listening_ports", lambda: list(st["listening"]))
    return st


def test_port_change_refused_when_a_generator_owns_the_config(services, fw, sshd_fake, sshd_owner_fake, monkeypatch):
    from awgbot.common import settings
    from awgbot.domain.gwssh import SshOwnerRefusal
    from awgbot.infra import sshd
    store, _ = fw
    store["app.network.ssh_port"] = 22
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    sshd_owner_fake["owner"] = sshd.SshdOwner("generator", "", None, "Ansible managed: do not edit",
                                              ["/etc/ssh/sshd_config"])
    with pytest.raises(SshOwnerRefusal) as ei:
        services.ssh_port_change(2222)
    assert ei.value.owner.kind == "generator" and ei.value.listening == 22
    assert store["app.network.ssh_port"] == 22 and not sshd_fake["set"]


def test_port_drift_warns_once_when_the_bot_owns_the_config(services, fw, sshd_owner_fake, monkeypatch):
    """sshd_config правили руками при включённом фильтре — сервер заперт молча.
    Владелец — бот: предупреждаем, не следуем; один раз на значение."""
    from awgbot.common import settings
    store, _ = fw
    store["app.network.ssh_port"] = 22
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    assert _drift(services) == []
    sshd_owner_fake["listening"] = [2222]
    assert _drift(services) == [], "фильтр выключен — никакой порт не заперт, тревога ложная"
    store["app.firewall.enabled"] = True
    notes = _drift(services)
    assert [(n.kind, n.role, n.fields) for n in notes] == [
        (ev.evt_firewall_ssh_port_locked, "admin", {"listening": 2222, "conf": 22})]
    assert events_load.catalog()[notes[0].kind].resolved("").mail_now, "письмом, если Telegram недоступен"
    assert store["app.network.ssh_port"] == 22, "не следуем"
    assert _drift(services) == [], "второй тик молчит"
    sshd_owner_fake["listening"] = [22]
    assert _drift(services) == []
    sshd_owner_fake["listening"] = [2222]
    assert len(_drift(services)) == 1, "новое расхождение — новое предупреждение"


def test_port_drift_is_followed_when_a_foreign_owner_sets_it(services, fw, sshd_owner_fake, monkeypatch):
    from awgbot.common import settings
    from awgbot.infra import sshd
    store, _ = fw
    store["app.network.ssh_port"] = 22
    store["app.firewall.enabled"] = True
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    sshd_owner_fake["owner"] = sshd.SshdOwner("generator", "", None, "managed by ansible", ["/etc/ssh/sshd_config"])
    sshd_owner_fake["listening"] = [2222]
    assert services.ssh_port_drift_notes() == []
    (note,) = eventkit.queued(services, ev.evt_firewall_ssh_port_followed)
    assert (note.variant, note.urgency, note.fields) == ("server", "normal",
                                                         {"before": 22, "after": 2222, "owner": "generator"})
    assert store["app.network.ssh_port"] == 2222, "чужой владелец — следуем, как агент"


def _drift(services) -> list:
    """Слова такта порта по порядку: уведомления, которые такт вернул, и события, которые он выпустил."""
    got: list = []
    events = eventto.fresh(services, lambda: got.extend(services.ssh_port_drift_notes()))
    return got + events


def _unknown(*_a):
    from awgbot.infra import sshd
    raise sshd.SshdError("порты sshd: служба хоста отказала (unavailable)")


def test_unknown_ports_are_not_read_as_no_drift(services, fw, sshd_owner_fake, monkeypatch):
    """Служба хоста не ответила про порты: это не «sshd не запущен» и не «расхождения
    нет» — отметка о сказанном остаётся, после ответа тот же порт второй раз не называют."""
    from awgbot.common import settings
    from awgbot.infra import sshd
    store, _ = fw
    store["app.network.ssh_port"] = 22
    store["app.firewall.enabled"] = True
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    sshd_owner_fake["listening"] = [2222]
    assert len(_drift(services)) == 1
    answer = sshd.listening_ports
    monkeypatch.setattr(sshd, "listening_ports", _unknown)
    d = services.ssh_port_drift()
    assert (d["known"], d["drift"], d["listening"]) == (False, False, None)
    assert _drift(services) == []
    assert services.db.get_state(services._SSH_DRIFT_KEY) == "2222", "отметка снята по «не узнать»"
    monkeypatch.setattr(sshd, "listening_ports", answer)
    assert _drift(services) == [], "повторное предупреждение о том же порте"
    assert store["app.network.ssh_port"] == 22


def test_an_unknown_owner_postpones_the_drift_decision(services, fw, sshd_owner_fake, monkeypatch):
    """Владелец решает, следовать за портом или предупреждать: не узнали — ни того, ни
    другого, и отметка не ставится — следующий такт скажет."""
    from awgbot.common import settings
    from awgbot.infra import sshd
    store, _ = fw
    store["app.network.ssh_port"] = 22
    store["app.firewall.enabled"] = True
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    sshd_owner_fake["listening"] = [2222]
    known = sshd.owner
    monkeypatch.setattr(sshd, "owner", _unknown)
    assert _drift(services) == []
    assert store["app.network.ssh_port"] == 22 and not services.db.get_state(services._SSH_DRIFT_KEY)
    monkeypatch.setattr(sshd, "owner", known)
    assert len(_drift(services)) == 1


def test_an_unknown_owner_refuses_the_port_change_and_the_screen_still_draws(services, fw, sshd_fake, sshd_owner_fake,
                                                                              monkeypatch):
    from awgbot.common import settings
    from awgbot.infra import sshd
    store, _ = fw
    store["app.network.ssh_port"] = 22
    monkeypatch.setattr(settings, "get_int", lambda k, d=0: int(store.get(k, d)))
    monkeypatch.setattr(sshd, "owner", _unknown)
    with pytest.raises(ServiceError, match="служба хоста отказала"):
        services.ssh_port_change(2222)
    assert store["app.network.ssh_port"] == 22 and not sshd_fake["set"]
    from types import SimpleNamespace
    spec = SimpleNamespace(ssh_port=22, ssh_allow4=[], ssh_allow6=[], unresolved=[], ssh_held=[], tunnel_admin4=[], nat=True)
    monkeypatch.setattr(nftguard, "status", lambda ips, **_kw: {"enabled": False, "present": False, "trial": 0,
                                                              "ufw": False, "spec": spec})
    st = services.firewall_screen()
    assert (st["owner"], st["sshd_down"], st["listening"]) == ("", False, 22)
    monkeypatch.setattr(sshd, "listening_ports", _unknown)
    st = services.firewall_screen()
    assert (st["sshd_down"], st["drift"]) == (False, False), "«не узнать» показано как «sshd не запущен»"


def test_own_firewall_changes_do_not_reapply_the_table_from_the_settings_hook(services, monkeypatch):
    """Кнопки раздела правят firewall.* через сервис, и он же применяет
    таблицу; хук планировщика на ту же правку применял её второй раз — два
    nft -f на клик. Свою правку сервис помечает, хук её пропускает."""
    seen = []
    from awgbot.common import settings
    settings.on_change("app.firewall", lambda k, v: seen.append(services.firewall_settings_changed_externally()))
    assert services.firewall_settings_changed_externally() is True
    with services._own_settings_change():
        settings.set_value("app.firewall.ssh_allow", ["203.0.113.7"])
    settings.set_value("app.firewall.ssh_allow", ["203.0.113.8"])
    assert seen == [False, True], seen
