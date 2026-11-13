"""Переезд профилей на второй интерфейс: финал переезда переставляет
основной интерфейс.
"""
import pytest

from awgbot.common import config
from awgbot.infra import awg as infra_awg

from tests.integration._migration_common import _seen, _twin

pytestmark = pytest.mark.integration


# ── финал переезда переставляет основной интерфейс ───────────────────────────

def test_finish_promotes_the_migration_interface(services, mig, make_active_client, monkeypatch):
    """Без этого шага переезд заканчивался наполовину: пиры на новом
    интерфейсе, а бот по-прежнему считает основным старый — и каждое НОВОЕ
    устройство рождается там, то есть на параметрах, ради ухода от которых всё
    и затевалось."""
    from awgbot.common import settings
    from awgbot.infra import awglock
    c = make_active_client(name="c", tg_id=7101)
    dc = services.add_device(c.id, "Тел")
    services.migration_start()
    _seen(services, _twin(services, dc.device_id).id, ago_days=0)

    written: dict = {}
    retired: list = []
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    monkeypatch.setattr(services, "_retire_interface", lambda name: retired.append(name))
    awglock.write_state(applied=1, target=2)
    monkeypatch.setattr(awglock, "protocol_id", lambda: "amnezia-awg3")

    removed, dropped, failed = services.migration_finish()
    assert not failed and removed

    assert written["app.awg.interface"] == config.MIGRATION_INTERFACE
    assert written["app.network.subnet_prefix"] == config.MIGRATION_SUBNET_PREFIX
    assert written["app.network.subnet_cidr"] == f"{config.MIGRATION_SUBNET_PREFIX}.0/24"
    assert isinstance(written["app.network.server_port"], int)
    assert written["app.awg.protocol_id"] == "amnezia-awg3", "новое поколение — новый протокол"
    assert written["app.awg.migration_interface"] == ""
    assert written["app.awg.migration_subnet_prefix"] == ""
    assert retired == [config.AWG_INTERFACE], "старый интерфейс не погашен"
    assert awglock.applied_generation() == 2 and awglock.target_generation() == 2
    assert services.agent.migration.promoted_pop() == config.MIGRATION_INTERFACE
    assert services.agent.migration.promoted_pop() == "", "имя отдаётся один раз"


def test_finish_without_generation_change_keeps_the_protocol_id(services, mig,
                                                                make_active_client, monkeypatch):
    """Ручной переезд (ротация обфускации, тот же класс совместимости) протокол
    в ссылках не трогает: значение вморожено в каждую выданную ссылку, менять
    его без нужды значит обнулить уже импортированные профили."""
    from awgbot.common import settings
    from awgbot.infra import awglock
    c = make_active_client(name="c", tg_id=7102)
    dc = services.add_device(c.id, "Тел")
    services.migration_start()
    _seen(services, _twin(services, dc.device_id).id, ago_days=0)
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    monkeypatch.setattr(services, "_retire_interface", lambda name: None)
    awglock.write_state(applied=2, target=2)
    services.migration_finish()
    assert "app.awg.protocol_id" not in written
    assert written["app.awg.interface"] == config.MIGRATION_INTERFACE


def test_promotion_is_skipped_when_the_new_port_cannot_be_read(services, mig,
                                                               make_active_client, monkeypatch):
    """Не прочитали параметры нового интерфейса — конфиг НЕ переписываем:
    полуприменённая перестановка оставила бы бота с именем интерфейса от одного
    сервера и портом от другого."""
    from awgbot.common import settings
    from awgbot.infra import awg as infra_awg
    c = make_active_client(name="c", tg_id=7103)
    dc = services.add_device(c.id, "Тел")
    services.migration_start()
    _seen(services, _twin(services, dc.device_id).id, ago_days=0)
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    monkeypatch.setattr(services, "_retire_interface", lambda name: None)

    def boom(*a, **k):
        raise infra_awg.AwgError("интерфейс не читается")
    monkeypatch.setattr(infra_awg, "read_server_params", boom)
    removed, dropped, failed = services.migration_finish()
    assert not failed and written == {} and services.agent.migration.promoted_pop() == ""


async def _finish_through_the_handler(services, fake_bot, make_active_client, monkeypatch, tg_id):
    from awgbot.bot.callbacks import SetCB
    from awgbot.bot.handlers import settings as sh
    from awgbot.common import settings
    from tests.conftest import FakeCallback, FakeMessage
    c = make_active_client(name="c", tg_id=tg_id)
    dc = services.add_device(c.id, "Тел")
    services.migration_start()
    _seen(services, _twin(services, dc.device_id).id, ago_days=0)
    monkeypatch.setattr(settings, "set_value", lambda k, v: [k])
    monkeypatch.setattr(services, "_retire_interface", lambda name: None)
    monkeypatch.setattr(services, "migration_available", lambda: True)
    monkeypatch.setattr(services, "migration_running", lambda: True)
    calls: list = []
    monkeypatch.setattr(services, "set_restart_wait", lambda c_, m: calls.append(("wait", c_, m)))
    monkeypatch.setattr(services, "restart_bot", lambda: calls.append(("restart",)))
    from tests.botagent import Thin
    services.ensure_admin_client()                       # администратор — участник: экран переезда ему
    nav = FakeMessage(chat_id=config.ADMIN_ID, user_id=config.ADMIN_ID, bot=fake_bot)
    cb = FakeCallback(message=nav, user_id=config.ADMIN_ID, bot=fake_bot)
    await Thin(services, config.ADMIN_ID, role="admin")(sh.migration_action, cb, SetCB(sec="mig", act="do", key="finish!"))
    return c, nav, calls


async def test_promotion_ui_tells_and_restarts(services, mig, fake_bot,
                                              make_active_client, monkeypatch):
    """Вторая половина промоушена: сказать и перезапустить. Без рестарта бот
    продолжит считать основным погашенный интерфейс, и каждое НОВОЕ устройство
    родится на мёртвом — поэтому под итогом одна кнопка «сейчас» без «Позже»,
    а не нажал — перезапуск назначен сам: окно не оставляем на усмотрение."""
    import asyncio
    from awgbot.bot.handlers.settings import actions
    monkeypatch.setattr(actions, "PROMOTED_RESTART_DELAY_S", 0.05)
    c, nav, calls = await _finish_through_the_handler(services, fake_bot, make_active_client, monkeypatch, 7110)

    said = [s for s in nav.sent if s[0] == "answer"]
    assert any("Основным интерфейсом назначен" in s[1] for s in said), said
    assert calls == [], "перезапуск раньше срока"
    last = [s for s in said if "Основным интерфейсом назначен" in s[1]][-1]
    assert "через минуту" in last[1]
    assert [[b.text for b in row] for row in last[2].inline_keyboard] == [["🔁 Перезапустить сейчас"]]
    await asyncio.sleep(0.3)
    assert calls and calls[-1] == ("restart",), "срок вышел, а перезапуск не назначен"
    assert calls[0][0] == "wait", "новому процессу нечего подменить панелью"


async def test_auto_restart_yields_to_the_button(services, mig, fake_bot, make_active_client, monkeypatch):
    """Админ нажал «сейчас» до срока — обещание уже стоит, отложенный перезапуск
    второй раз не дёргает systemctl."""
    import asyncio
    from awgbot.bot.handlers.settings import actions
    monkeypatch.setattr(actions, "PROMOTED_RESTART_DELAY_S", 0.05)
    c, nav, calls = await _finish_through_the_handler(services, fake_bot, make_active_client, monkeypatch, 7111)
    services.db.set_state("restart_wait", f"{config.ADMIN_ID}:1")        # кнопка: обещание уже стоит
    await asyncio.sleep(0.3)
    assert calls == []


async def test_until_the_restart_the_monitor_is_quiet_and_devices_are_refused(
        services, mig, fake_bot, make_active_client, monkeypatch):
    """Между финалом и перезапуском config.* — от погашенного интерфейса:
    проверка «сервер жив» шла бы по нему (ложная тревога), новое устройство
    родилось бы на нём. Отметка «ждёт перезапуска» глушит первое и отказывает
    во втором; старт нового процесса её снимает."""
    from awgbot.bot.handlers.settings import actions
    from awgbot.domain.services import ServiceError
    monkeypatch.setattr(actions, "PROMOTED_RESTART_DELAY_S", 600)
    c, nav, calls = await _finish_through_the_handler(services, fake_bot, make_active_client, monkeypatch, 7112)
    assert services.migration_restart_pending() == config.MIGRATION_INTERFACE
    monkeypatch.setattr(infra_awg, "awg_responding", lambda: False)      # погашенный интерфейс не отвечает
    assert services.server_ok() is True, "тревога по погашенному интерфейсу"
    with pytest.raises(ServiceError, match="перезапуска"):
        services.add_device(c.id, "Ещё")
    services.migration_restart_done()                                     # старт нового процесса
    assert services.migration_restart_pending() == ""
    assert services.server_ok() is False
    for t in list(actions._BG):
        t.cancel()


def test_write_state_failure_does_not_pretend_it_worked(tmp_path, monkeypatch, caplog):
    """Поколение не записалось — это надо увидеть в журнале: иначе переезд
    «завершён», а бот просит его снова при каждом старте."""
    from awgbot.infra import awglock
    monkeypatch.setattr(awglock, "STATE_PATH", tmp_path / "нет-каталога" / "awg.state")
    monkeypatch.setattr(awglock.Path, "mkdir",
                        lambda self, **kw: (_ for _ in ()).throw(OSError("только чтение")))
    with caplog.at_level("WARNING"):
        awglock.write_state(applied=2, target=0)
    assert any("awg.state" in r.message for r in caplog.records)


def test_partial_config_write_during_promotion_is_reported(services, mig,
                                                           make_active_client, monkeypatch, caplog):
    """Часть ключей записалась, часть нет — конфиг с новым интерфейсом и старым
    портом. Промоушен обязан сказать об этом, а не вернуть «всё хорошо»."""
    from awgbot.common import settings
    c = make_active_client(name="c", tg_id=7111)
    dc = services.add_device(c.id, "Тел")
    services.migration_start()
    _seen(services, _twin(services, dc.device_id).id, ago_days=0)
    written: list = []

    def flaky(key, value):
        written.append(key)
        if key == "app.network.server_port":
            raise RuntimeError("ruamel: файл занят")
        return [key]
    monkeypatch.setattr(settings, "set_value", flaky)
    monkeypatch.setattr(services, "_retire_interface", lambda name: None)
    with caplog.at_level("WARNING"):
        removed, dropped, failed = services.migration_finish()
    assert not failed and removed
    assert services.agent.migration.promoted_pop() == "", "полуприменённая перестановка выдана за успех"
    assert any("app.yaml" in r.message for r in caplog.records)


def test_retire_interface_lowers_and_disables(core_inproc):
    """Старый интерфейс гасится и снимается с автозагрузки (оба шага — у службы
    хоста, одной операцией) — иначе он поднимется после ребута пустым и будет
    держать порт. Вниз — остановкой юнита (systemd и ядро здесь подставные:
    остановка юнита исполняет его ExecStop). Конфиг остаётся."""
    from awgbot.core.os.host import Done
    from awgbot.domain.migration import MigrationMixin
    awg = core_inproc.awg().put("awg0", "[Interface]\nAddress = 10.8.1.1/24\n")

    def stop(argv, stdin):
        awg.kernel.pop("awg0", None)
        return Done(0, "", "")
    core_inproc.host.on(("systemctl", "stop", "awg-quick@awg0"), stop)
    MigrationMixin._retire_interface("awg0")
    assert core_inproc.host.commands() == [("awg", "show", "awg0", "listen-port"),
                                           ("systemctl", "stop", "awg-quick@awg0"),
                                           ("awg", "show", "awg0", "listen-port"),
                                           ("systemctl", "disable", "awg-quick@awg0")]
    assert "awg0" not in awg.kernel and awg.path("awg0") in core_inproc.host.files


@pytest.mark.parametrize("step", ["down", "disable", "no_conf", "guest", "host_service"])
def test_a_retire_that_fails_is_a_journal_line_and_the_finale_goes_on(core_inproc, monkeypatch, caplog, step):
    """Отказ любого шага — предупреждение в журнал, исключения нет: финал
    переезда уже переписал app.yaml и обязан дойти до конца. Не опустился —
    с автозагрузки всё равно снят."""
    from awgbot.common import config
    from awgbot.core.os.host import Done
    from awgbot.domain.migration import MigrationMixin
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    awg = core_inproc.awg()
    if step != "no_conf":
        awg.put("awg0", "[Interface]\nAddress = 10.8.1.1/24\n")
    if step == "down":
        core_inproc.host.on(("awg-quick", "down"), Done(1, "", "awg-quick: PostDown failed\n"))
        core_inproc.host.on(("ip", "link", "show", "dev", "awg0"), Done(0, "7: awg0: <UP>\n", ""))
    elif step == "disable":
        core_inproc.host.on(("systemctl", "disable"), Done(1, "", "Failed to disable unit\n"))
    elif step == "guest":
        monkeypatch.setattr(config, "GUEST", True)
    elif step == "host_service":
        def absent():
            raise RemoteError("unavailable", {"why": "absent"}, via="core")
        monkeypatch.setattr(coreclient, "iface", absent)
    with caplog.at_level("WARNING"):
        MigrationMixin._retire_interface("awg0")
    (line,) = [r.getMessage() for r in caplog.records if "promote:" in r.getMessage()]
    assert "интерфейс awg0 не погашен" in line, line
    want = {"down": "awg-quick: awg-quick: PostDown failed", "disable": "systemctl: Failed to disable unit",
            "no_conf": "invalid", "guest": "гостевой экземпляр", "host_service": "повтори позже"}[step]
    assert want in line, line
    cmds = core_inproc.host.commands()
    if step == "down":
        assert cmds[-1] == ("systemctl", "disable", "awg-quick@awg0"), "не опустился — с автозагрузки не снят"
    if step in ("no_conf", "guest", "host_service"):
        assert cmds == [], "до программ дело дойти не должно"
