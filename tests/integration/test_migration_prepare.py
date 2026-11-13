"""Переезд профилей на второй интерфейс: переезд по кнопке — подготовка
второго интерфейса и симметричный запрет.
"""
import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.proto.errors import ApiError

from tests.corekit import SCRIPTS
from tests.integration._migration_common import _seen, _twin

pytestmark = pytest.mark.integration

INIT = SCRIPTS + "awg-server-init.sh"                 # скрипт установщика — его запускает служба хоста
INIT_OUT = "LISTEN_PORT=443\nCREATED=1\n"


def _init_runs(core):
    return [e for e in core.host.events if e.kind == "run" and e.argv[0] == INIT]


# ── переезд по кнопке: подготовка и симметричный запрет ──────────────────────

def test_prepare_is_blocked_while_a_generation_migration_runs(services, mig,
                                                              make_active_client, monkeypatch):
    """Переезд по поколению и переезд по кнопке — один механизм, и цель у него
    ровно одна. Затей второй поверх первого, и профили размажутся по трём
    интерфейсам, откуда их нечем мигрировать."""
    from awgbot.domain.migration import ServiceErrorMigration
    from awgbot.infra import awglock
    c = make_active_client(name="c", tg_id=7120)
    services.add_device(c.id, "Тел")
    services.migration_start()
    awglock.write_state(applied=1, target=2)
    assert services.agent.migration.generation_driven() is True
    reason = services.migration_blocked_reason()
    assert "поколение 2" in reason and "завершиться" in reason
    with pytest.raises(ServiceErrorMigration):
        services.migration_prepare()


def test_prepare_is_blocked_while_any_migration_runs(services, mig, make_active_client,
                                                     monkeypatch):
    from awgbot.domain.migration import ServiceErrorMigration
    from awgbot.infra import awglock
    c = make_active_client(name="c", tg_id=7121)
    services.add_device(c.id, "Тел")
    services.migration_start()
    awglock.write_state(applied=1, target=1)
    assert not services.agent.migration.generation_driven()
    assert services.migration_blocked_reason() == "переезд уже идёт"
    with pytest.raises(ServiceErrorMigration):
        services.migration_prepare()


def test_prepare_raises_the_interface_and_writes_the_keys(services, monkeypatch, tmp_path, core_inproc):
    """Подготовка делает ровно две вещи: поднимает интерфейс тем же скриптом,
    что и установщик (его запускает служба хоста), и записывает ключи переезда.
    Без второго рычаг не появится, без первого рождать двойников будет негде.
    Скрипту — имя, подсеть, порт и каталог конфигов службы хоста; окружение
    бота ему не достаётся."""
    from awgbot.common import settings
    monkeypatch.setenv("BOT_TOKEN", "DUMMY")
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "SUBNET_PREFIX", "10.8.1")
    (tmp_path / "awg0.conf").write_text("Address = 10.8.1.1/24\n", encoding="utf-8")
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    core_inproc.host.on((INIT,), Done(0, INIT_OUT, "[awg-server] создан\n"))

    res = services.migration_prepare(port=443)
    assert res["iface"] == "awg1" and res["port"] == "443"
    assert res["subnet"] == "10.9.1.0/24", "подсеть выбрана свободная"
    (run,) = _init_runs(core_inproc)
    assert run.argv == (INIT,) and run.timeout == 180
    assert run.env == {"AWG_IF": "awg1", "LISTEN_PORT": "443", "SUBNET_PREFIX": "10.9.1",
                       "AWG_QUICK_DIR": str(tmp_path)}, "скрипту — ровно названное, каталог — службы хоста"
    assert written["app.awg.migration_interface"] == "awg1"
    assert written["app.awg.migration_subnet_prefix"] == "10.9.1"


def test_prepare_refuses_a_nonsense_port(services, monkeypatch):
    from awgbot.domain.migration import ServiceErrorMigration
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    with pytest.raises(ServiceErrorMigration, match="порт"):
        services.migration_prepare(port=70000)


def test_prepare_without_a_port_reads_the_one_the_script_chose(services, monkeypatch, tmp_path, core_inproc):
    from awgbot.common import settings
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    core_inproc.host.on((INIT,), Done(0, "LISTEN_PORT=31337\nCREATED=1\n", ""))
    assert services.migration_prepare()["port"] == "31337"
    assert "LISTEN_PORT" not in _init_runs(core_inproc)[0].env


def test_failed_interface_leaves_the_config_untouched(services, monkeypatch, tmp_path, core_inproc):
    """Скрипт не отработал — ключи не пишем: рычаг, указывающий на
    несуществующий интерфейс, роняет старт переезда, а выглядит как готовность.
    Человеку — последние пять строк вывода скрипта, как прежде."""
    from awgbot.common import settings
    from awgbot.domain.migration import ServiceErrorMigration
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v))
    lines = [f"строка {i}" for i in range(1, 8)] + ["[awg-server:ОШИБКА] порт занят"]
    core_inproc.host.on((INIT,), Done(1, "", "\n".join(lines) + "\n"))
    with pytest.raises(ServiceErrorMigration) as ei:
        services.migration_prepare()
    assert str(ei.value) == "второй интерфейс не поднят:\n" + "\n".join(lines[-5:]), str(ei.value)
    assert written == {}


@pytest.mark.parametrize("answer, want", [
    (ApiError("failed", {"cmd": "awg-server-init.sh", "why": "timeout", "tail": ""}), "не отработал за 180 с"),
    (ApiError("unavailable", {"cmd": "awg-server-init.sh"}), "unavailable"),
    (ApiError("failed", {"cmd": "awg-server-init.sh", "why": "spawn", "os": "EACCES"}), "spawn")],
    ids=["hang", "no-script", "spawn"])
def test_a_script_that_hangs_or_does_not_start_writes_no_keys(services, monkeypatch, tmp_path, core_inproc, answer, want):
    """Срок вышел или скрипт не запустился — тот же отказ словами, ключи не
    пишутся (прежде — `TimeoutExpired`/`OSError` той же строкой)."""
    from awgbot.common import settings
    from awgbot.domain.migration import ServiceErrorMigration
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v))
    core_inproc.host.on((INIT,), answer)
    with pytest.raises(ServiceErrorMigration) as ei:
        services.migration_prepare()
    assert str(ei.value).startswith("второй интерфейс не поднят:") and want in str(ei.value), str(ei.value)
    assert written == {}


@pytest.mark.parametrize("name, why, want", [("unavailable", "connect", "служба хоста отказала (unavailable, connect) — повтори позже"),
                                             ("busy", "job", "служба хоста занята (job) — повтори позже"),
                                             ("timeout", "", "служба хоста отказала (timeout)")])
def test_a_host_service_that_refuses_writes_no_keys_and_says_so(services, monkeypatch, tmp_path, name, why, want):
    """Служба хоста недоступна или занята таким же заданием: интерфейс не
    заводился, ключи не пишутся, слова — о службе хоста и с «повтори позже»,
    когда повтор имеет смысл."""
    from awgbot.common import settings
    from awgbot.domain.migration import ServiceErrorMigration
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v))

    def refuse():
        raise RemoteError(name, {"why": why} if why else {}, via="core")
    monkeypatch.setattr(coreclient, "iface", refuse)
    with pytest.raises(ServiceErrorMigration) as ei:
        services.migration_prepare()
    assert str(ei.value) == f"второй интерфейс не поднят: интерфейс awg1: {want}", str(ei.value)
    assert "core" not in str(ei.value) and written == {}


def test_the_guest_instance_does_not_reach_the_host_service(services, monkeypatch, tmp_path, core_inproc):
    from awgbot.common import settings
    from awgbot.domain.migration import ServiceErrorMigration
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "GUEST", True)
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v))
    with pytest.raises(ServiceErrorMigration, match="гостевой экземпляр"):
        services.migration_prepare()
    assert not [c for c in core_inproc.calls if c.startswith(("iface.define", "job."))] and written == {}


def test_failed_settings_write_takes_the_raised_interface_down(services, monkeypatch, tmp_path, core_inproc):
    """Интерфейс поднят, запись ключей в app.yaml упала: интерфейс опускается и
    конфиг убирается. Иначе следующая попытка сочла бы awg1 занятым и подняла
    awg2, а первый висел бы поднятым без хозяина."""
    from awgbot.common import settings
    from awgbot.domain.migration import ServiceErrorMigration
    monkeypatch.setattr(config, "MIGRATION_INTERFACE", "")
    monkeypatch.setattr(config, "MIGRATION_SUBNET_PREFIX", "")
    monkeypatch.setattr(config, "AWG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(config, "SUBNET_PREFIX", "10.8.1")
    (tmp_path / "awg0.conf").write_text("Address = 10.8.1.1/24\n", encoding="utf-8")
    awg = core_inproc.awg()                                     # интерфейсы хоста: тот же каталог, что у бота

    def init(argv, stdin):                                      # скрипт установщика поднял интерфейс
        conf = "Address = 10.9.1.1/24\n"
        (tmp_path / "awg1.conf").write_text(conf, encoding="utf-8")
        awg.put("awg1", conf)
        return Done(0, INIT_OUT, "")
    core_inproc.host.on((INIT,), init)

    def refuse(k, v):
        raise OSError("app.yaml: только чтение")
    monkeypatch.setattr(settings, "set_value", refuse)
    with pytest.raises(ServiceErrorMigration, match="не записаны"):
        services.migration_prepare(port=443)
    calls = core_inproc.host.commands()
    assert ("awg-quick", "down", awg.path("awg1")) in calls and "awg1" not in awg.kernel, "поднятый интерфейс не опущен"
    assert ("systemctl", "disable", "awg-quick@awg1") in calls
    assert not (tmp_path / "awg1.conf").exists(), "конфиг сиротой остался — имя занято"
    assert (tmp_path / "awg0.conf").exists()

    # повтор берёт то же имя, а не следующее
    core_inproc.host.files.pop(awg.path("awg1"), None)
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    assert services.migration_prepare(port=443)["iface"] == "awg1"


def test_finish_prunes_old_kernel_builds_only_after_a_generation_change(services, mig,
                                                                        make_active_client, monkeypatch):
    """Прежняя сборка ядра держится до финала переезда по поколению — и
    убирается ровно на нём. Ручной переезд (то же поколение) сборки не трогает:
    там и убирать нечего."""
    from awgbot.common import settings
    from awgbot.infra import awglock
    pruned: list = []
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    monkeypatch.setattr(services, "_retire_interface", lambda name: None)
    monkeypatch.setattr(services, "_prune_old_kernel_builds", lambda: pruned.append(1))

    c = make_active_client(name="c", tg_id=7130)
    dc = services.add_device(c.id, "Тел")
    services.migration_start()
    _seen(services, _twin(services, dc.device_id).id, ago_days=0)
    awglock.write_state(applied=1, target=2)
    services.migration_finish()
    assert pruned == [1], "на финале смены поколения прежняя сборка должна уйти"

    pruned.clear()
    services.migration_restart_done()                     # бот перезапущен после первого переезда
    c2 = make_active_client(name="c2", tg_id=7131)
    dc2 = services.add_device(c2.id, "Тел")
    services.migration_start()
    _seen(services, _twin(services, dc2.device_id).id, ago_days=0)
    awglock.write_state(applied=2, target=2)
    services.migration_finish()
    assert pruned == [], "ручной переезд сборки ядра не касается"
