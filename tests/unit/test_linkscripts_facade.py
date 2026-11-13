"""Фасад скриптов линков стороны сервера (`infra/linkscripts.py`) и методы
сервисов над ним: `_run_link_script` (линк слота) и `_run_pair_script` (линк
пары). Скрипты запускает служба хоста; сервисы получают прежние ответы и
прежние тексты ошибок.

Хост — подставной (`core_inproc`): скрипт — его ответ.

Цена ошибки:
- текст отказа сменился — он уходит человеку в уведомление и карточку шлюза,
  а «ОШИБКА: …» скрипта — единственное, по чему видно причину;
- отказ службы хоста («занята», «недоступна») вышел не `ServiceError` —
  вызывающие откатывают шаг и повторяют тактом только по `ServiceError`:
  иное исключение роняет выдачу команды подключения на полпути, а на старте
  — принятие линков;
- ключи обвязки шлюза или пустые значения дошли до службы хоста — она
  отказывает всему прогону за ключ вне перечня, смена ключей линка встаёт;
- значения приглашения не дошли словарём — приглашение не собирается;
- гостевой экземпляр дошёл до службы хоста — правит линки самого хоста.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.common import config
from awgbot.core.link import pair as P
from awgbot.core.link import slot as S
from awgbot.core.os.host import Done
from awgbot.domain.services import ServiceError
from awgbot.infra import coreclient, linkscripts
from awgbot.proto.errors import ApiError, RemoteError
from tests.corekit import SCRIPTS
from tests.unit.test_core_link_server import HOST_TIMEOUT, OBF, PAIR_ENV, PID, SLOT_ENV, STAGE_OUT, _k

pytestmark = pytest.mark.unit

SLOT = SCRIPTS + S.SCRIPT
PAIR = SCRIPTS + P.SCRIPT
BUSY = ApiError("busy", {"why": "lock", "what": "link.slot", "seconds": 5})


def _runs(core, script):
    return [e for e in core.host.events if e.kind == "run" and e.argv[0] == script]


def _absent():
    raise RemoteError("unavailable", {"why": "absent"}, via="core")


# ── линк слота ───────────────────────────────────────────────────────────────

def test_the_slot_mode_and_environment_reach_the_script(services, core_inproc):
    assert services._run_link_script("--rekey-stage", dict(SLOT_ENV)) is None
    (run,) = _runs(core_inproc, SLOT)
    assert run.argv == (SLOT, "--rekey-stage") and {k: run.env[k] for k in SLOT_ENV} == SLOT_ENV


def test_gateway_setup_keys_and_empty_values_stay_with_the_agent(services, core_inproc):
    """Окружение слота собирается общим словарём: ключи обвязки шлюза
    (`LAN_MODE`, `LAN_SUBNETS`, `RESOLVER`) скрипт линка не читает, а пустое
    значение для него — то же, что отсутствие."""
    env = {**SLOT_ENV, "LAN_MODE": "1", "LAN_SUBNETS": "192.168.1.0/24", "RESOLVER": "192.168.1.1",
           "PEER_LAN_NETS": "", "LINK_I1": "", "ENDPOINT_HOST": ""}
    services._run_link_script("--rekey-stage", env)
    (run,) = _runs(core_inproc, SLOT)
    assert set(run.env) == {"LINK_IF", "LINK_PORT", "LINK_CIDR", "LINK_KEEPALIVE", "CONF_DIR"}, run.env


@pytest.mark.parametrize("value", ["abc", "25-35-45", "25 "])
def test_a_keepalive_the_script_would_replace_is_not_sent(services, core_inproc, value):
    """Keepalive не по форме скрипт и сам заменял умолчанием; служба хоста за
    него отказала бы всему прогону — линк встал бы из-за мусора в настройке."""
    services._run_link_script("--reassert", {**SLOT_ENV, "LINK_KEEPALIVE": value})
    (run,) = _runs(core_inproc, SLOT)
    assert "LINK_KEEPALIVE" not in run.env


def test_the_whole_rekey_environment_of_a_slot_passes_the_host_service(services, core_inproc, make_active_client,
                                                                        monkeypatch):
    """Окружение смены ключей настоящего слота (с локальной сетью и I1)
    проходит перечень и формы службы хоста целиком."""
    cl = make_active_client(name="Шлюзы", tg_id=7001)
    dev = services.add_device(cl.id, "GW1").device_id
    services.db.gateway_add(dev, "awglink", 443, "10.99.99.0/30", slot_id=1)
    gw = services.db.gateway(1)
    i1 = "<b 0x" + "c7" * 1400 + "><r 16>"
    services._run_link_script("--rekey-stage", services.agent.rekey.env(gw, i1))
    services._run_link_script("--join-stage", {**services._slot_env(gw), "JOIN_ID": PID, "JOIN_PREV": "1"})
    first, second = _runs(core_inproc, SLOT)
    assert first.env["LINK_I1"] == i1 and first.env["LINK_IF"] == "awglink" and "LAN_MODE" not in first.env
    assert second.env["JOIN_ID"] == PID and second.env["JOIN_PREV"] == "1"


def test_the_slot_script_failure_reason_is_its_error_line(services, core_inproc):
    core_inproc.host.on((SLOT,), Done(1, "── Стадия\n  ОШИБКА: порт 51821 занят\n  подробности ниже\n", "awg: noise\n"))
    with pytest.raises(ServiceError) as ei:
        services._run_link_script("--rekey-stage", dict(SLOT_ENV))
    assert str(ei.value) == "скрипт линка (--rekey-stage) не отработал: ОШИБКА: порт 51821 занят"


def test_without_an_error_line_the_reason_is_the_tail_of_the_output(services, core_inproc):
    core_inproc.host.on((SLOT,), Done(2, "--- \n", "routing-link-setup.sh: порт линка (LINK_PORT) не по форме\n"))
    with pytest.raises(ServiceError, match=r"(?s)скрипт линка \(--adopt\) не отработал: .*LINK_PORT\) не по форме$"):
        services._run_link_script("--adopt", dict(SLOT_ENV))


def test_a_slot_script_over_its_ceiling_keeps_the_former_words(services, core_inproc):
    core_inproc.host.on((SLOT,), HOST_TIMEOUT)
    with pytest.raises(ServiceError) as ei:
        services._run_link_script("--rekey-commit", dict(SLOT_ENV))
    assert str(ei.value) == "скрипт линка (--rekey-commit) не уложился в 110 с"


def test_a_busy_host_service_is_a_service_error_asking_to_retry(services, core_inproc):
    core_inproc.host.on((SLOT,), BUSY)
    with pytest.raises(ServiceError) as ei:
        services._run_link_script("--join-stage", dict(SLOT_ENV))
    assert str(ei.value) == "скрипт линка (--join-stage): служба хоста занята (lock) — повтори позже"
    assert "core" not in str(ei.value)


def test_an_absent_host_service_is_a_service_error_asking_to_retry(services, monkeypatch):
    monkeypatch.setattr(coreclient, "link", _absent)
    with pytest.raises(ServiceError, match=r"служба хоста отказала \(unavailable, absent\) — повтори позже$"):
        services._run_link_script("--reassert", dict(SLOT_ENV))
    with pytest.raises(ServiceError, match=r"^скрипт линка пары \(--rollback\): служба хоста отказала .* — повтори позже$"):
        services._run_pair_script("--rollback", dict(PAIR_ENV))


def test_a_value_refused_by_the_host_service_names_the_key(services, core_inproc):
    with pytest.raises(ServiceError) as ei:
        services._run_link_script("--rekey", {**SLOT_ENV, "LINK_CIDR": "10.99.99.1/30"})
    assert str(ei.value) == "скрипт линка (--rekey): служба хоста отказала (invalid, shape) — env.LINK_CIDR"
    assert _runs(core_inproc, SLOT) == []


@pytest.mark.parametrize("mode", ["--apply", "--down", "rekey stage", ""])
def test_a_mode_outside_the_list_is_a_service_error_without_the_script(services, core_inproc, mode):
    with pytest.raises(ServiceError, match="скрипт линка"):
        services._run_link_script(mode, dict(SLOT_ENV))
    assert _runs(core_inproc, SLOT) == []


# ── вызывающие: отказ службы хоста на старте ─────────────────────────────────

def test_adopting_links_at_start_survives_a_busy_host_service(services, core_inproc, make_active_client, monkeypatch,
                                                              tmp_path, caplog):
    """Принятие линков на старте: служба хоста занята — строка в журнал,
    линк не принят, исключения нет; следующий старт повторит."""
    cl = make_active_client(name="Шлюзы", tg_id=7001)
    services.db.gateway_add(services.add_device(cl.id, "GW1").device_id, "awglink", 443, "10.99.99.0/30", slot_id=1)
    awg_dir = tmp_path / "awg"; awg_dir.mkdir()
    (awg_dir / "awglink.conf").write_text("[Interface]\n", encoding="utf-8")
    monkeypatch.setattr(config, "AWG_DIR", str(awg_dir))
    monkeypatch.setattr(type(services), "_SYS_NET", str(tmp_path / "net"))
    core_inproc.host.on((SLOT, "--adopt"), BUSY)
    with caplog.at_level(logging.WARNING):
        assert services.gateway_links_adopt() == []
    assert any("awglink не принят" in r.getMessage() and "занята" in r.getMessage() for r in caplog.records)
    core_inproc.host.on((SLOT, "--adopt"), Done(0, "", ""))
    assert services.gateway_links_adopt() == ["awglink"]


def test_the_unit_migration_at_start_refuses_with_a_service_error(services, core_inproc, monkeypatch):
    """Переезд юнита первого линка: отказ службы хоста — `ServiceError`, как
    прежде отказ скрипта (старт ловит его и пишет в журнал)."""
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(type(services), "_link_units_stale", lambda self: True)
    core_inproc.host.on((SLOT, "--reassert"), BUSY)
    with pytest.raises(ServiceError, match="занята"):
        services.gateway_units_migrate()
    core_inproc.host.on((SLOT, "--reassert"), Done(0, "", ""))
    assert services.gateway_units_migrate() is True
    assert _runs(core_inproc, SLOT)[-1].env["LINK_IF"] == "awglink"


# ── линк пары ────────────────────────────────────────────────────────────────

def test_the_pair_values_come_back_as_a_dict(services, core_inproc):
    core_inproc.host.on((PAIR, "--stage"), Done(0, STAGE_OUT, ""))
    kv = services._run_pair_script("--stage", dict(PAIR_ENV))
    assert kv == {"PAIR_VPS_PUB": _k("vpspub"), "PAIR_PEER_PRIV": _k("peerpriv"), "PAIR_PEER_PUB": _k("peerpub"), **OBF}
    (run,) = _runs(core_inproc, PAIR)
    assert run.argv == (PAIR, "--stage") and {k: run.env[k] for k in PAIR_ENV} == PAIR_ENV


def test_a_pair_mode_without_values_gives_an_empty_dict_and_drops_an_empty_id(services, core_inproc):
    """Снятие пары после сопряжения: приглашения уже нет — `PAIR_ID` пуст и до скрипта не идёт."""
    assert services._run_pair_script("--rollback", {**PAIR_ENV, "PAIR_ID": ""}) == {}
    (run,) = _runs(core_inproc, PAIR)
    assert "PAIR_ID" not in run.env


def test_the_pair_script_failure_reason_is_its_error_line(services, core_inproc):
    core_inproc.host.on((PAIR,), Done(1, STAGE_OUT + "ОШИБКА: линк пары не поднялся\n", "awg-quick: noise\n"))
    with pytest.raises(ServiceError) as ei:
        services._run_pair_script("--stage", dict(PAIR_ENV))
    assert str(ei.value) == "скрипт линка пары (--stage) не отработал: ОШИБКА: линк пары не поднялся"


def test_a_pair_script_over_its_ceiling_keeps_the_former_words(services, core_inproc):
    core_inproc.host.on((PAIR,), HOST_TIMEOUT)
    with pytest.raises(ServiceError) as ei:
        services._run_pair_script("--join", dict(PAIR_ENV))
    assert str(ei.value) == "скрипт линка пары (--join) не уложился в 110 с"


def test_a_secret_of_the_wrong_shape_is_refused_by_the_host_service_in_words(services, core_inproc):
    with pytest.raises(ServiceError) as ei:
        services._run_pair_script("--set-peer", {**PAIR_ENV, "PAIR_PSK": "DUMMY\nPostUp = id"})
    assert str(ei.value) == "скрипт линка пары (--set-peer): служба хоста отказала (invalid, shape) — env.PAIR_PSK"
    assert _runs(core_inproc, PAIR) == []


# ── гостевой экземпляр ───────────────────────────────────────────────────────

def test_the_guest_instance_never_reaches_the_host_service(services, core_inproc, monkeypatch):
    """Гостевой экземпляр линки хоста не трогает: отказ `ServiceError` до
    обращения к службе хоста."""
    asked = []
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(coreclient, "link", lambda: asked.append("link") or (_ for _ in ()).throw(AssertionError))
    for call in (lambda: services._run_link_script("--reassert", dict(SLOT_ENV)),
                 lambda: services._run_link_script("--rollback", dict(SLOT_ENV)),
                 lambda: services._run_pair_script("--stage", dict(PAIR_ENV)),
                 lambda: services._run_pair_script("--rollback", dict(PAIR_ENV))):
        with pytest.raises(ServiceError, match="гостевой экземпляр"):
            call()
    with pytest.raises(linkscripts.LinkScriptError, match="гостевой"):
        linkscripts.slot("--adopt", dict(SLOT_ENV))
    assert asked == [] and core_inproc.calls == [] and core_inproc.host.events == [], "гость дошёл до службы хоста"


def test_the_facade_is_the_only_caller_of_the_two_operations():
    """Скрипты линков сервера зовёт только фасад: прямой запуск процесса или
    вызов операции мимо него обошёл бы отказ гостя и перевод отказов."""
    from pathlib import Path
    root = Path(linkscripts.__file__).resolve().parents[1]
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith("core/") or rel == "infra/linkscripts.py":
            continue
        text = path.read_text(encoding="utf-8")
        assert "slot_run(" not in text and "pair_run(" not in text, rel
    for rel in ("domain/services/gateway_link/link.py", "agent/reserve/pair/invite.py"):
        assert "subprocess" not in (root / rel).read_text(encoding="utf-8"), rel
