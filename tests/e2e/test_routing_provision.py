"""
Развёртывание условной маршрутизации из бота (docs/ROADMAP.md, п.8).

Раньше это были три команды в SSH из README плюс правка app.yaml руками: каждая
с ключами, которые легко перепутать, и ни одна не проверяла, что предыдущая
отработала. Теперь — кнопка, и она обязана быть честной: не оставлять обвязку
наполовину и не притворяться, что функция заработала без перезапуска.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settings as sh
from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.domain.services import ServiceError
from tests.conftest import FakeCallback, FakeMessage
from tests.corekit import SCRIPTS

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


async def test_section_offers_provisioning_before_anything_exists(services, fake_bot, monkeypatch):
    monkeypatch.setattr(config, "ROUTING_ENABLED", False)
    monkeypatch.setattr(services, "routing_provisioned", lambda: False)
    text, markup = await sh._screen("rt", services)
    assert text.startswith("🛰 <b>Шлюзы</b> · 🇷🇺 РФ-доступ не развёрнут\n"), text
    assert "dnsmasq" in text and "линк" in text, "сказано, что именно сделает кнопка"
    rows = [[b.text for b in row] for row in markup.inline_keyboard]
    assert rows == [["🚀 Развернуть"], ["⬅️ В меню"]], "одно действие и выход — больше тут делать нечего"
    assert SetCB.unpack(markup.inline_keyboard[0][0].callback_data) == SetCB(sec="rt", act="do", key="provision")


async def test_provisioned_but_asleep_says_how_to_wake_and_offers_only_the_exit(services, monkeypatch):
    """Обвязка есть, но интерфейс линка читается при старте — до перезапуска
    функция спит: экран предлагает перезапустить сейчас или позже и не
    предлагает кнопок, которые ничего не сделают."""
    monkeypatch.setattr(config, "ROUTING_ENABLED", False)
    monkeypatch.setattr(services, "routing_provisioned", lambda: True)
    text, markup = await sh._screen("rt", services)
    assert text == ("🛰 <b>Шлюзы</b> · 🇷🇺 РФ-доступ ждёт перезапуска бота\n"
                    "На сервере всё готово — РФ-доступ заработает после перезапуска бота")
    assert [[b.text for b in row] for row in markup.inline_keyboard] == [["🔁 Перезапустить сейчас"], ["⬅️ Позже"]]
    assert SetCB.unpack(markup.inline_keyboard[0][0].callback_data) == SetCB(sec="svc", act="do", key="bot!")


async def test_provisioning_offers_a_restart_after_success(services, fake_bot, monkeypatch):
    """Интерфейс линка читается при старте: без перезапуска функция осталась бы
    спящей — итог предлагает перезапустить сейчас или позже, сам бот не
    перезапускается (момент выбирает человек)."""
    calls = []
    # кнопка зовёт операцию модуля маршрутизации — тело подменено у модуля агента
    monkeypatch.setattr(services.agent.routing, "routing_provision", lambda: calls.append("go") or "хвост вывода")
    monkeypatch.setattr(services, "set_restart_wait", lambda c, m: calls.append("wait"))
    monkeypatch.setattr(services, "restart_bot", lambda: calls.append("restart"))
    # кнопка «🚀 Развернуть» по порядку фильтров попадает в routing_action
    # (sec="rt", act="do") — он и обязан её обработать, а не промолчать
    from tests.e2e.test_settings_layout import _first_matching_handler
    assert _first_matching_handler(sh.router, SetCB(sec="rt", act="do", key="provision")) == "routing_action"
    cb, nav = _acb(fake_bot)
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key="provision"), services)
    assert calls == ["go"], "перезапуск — только по кнопке"
    assert cb.answers == [("Разворачиваю…", False)], "ответ на колбэк — ровно один"
    done = [s for s in nav.sent if s[0] == "answer"]
    assert done and done[-1][1].startswith("✅ РФ-доступ развёрнут на сервере")
    assert "подключи шлюз — «🛰 Шлюзы» на главной" in done[-1][1], "следующий шаг и где его искать названы"
    assert [[b.text for b in row] for row in done[-1][2].inline_keyboard] == [["🔁 Перезапустить сейчас"], ["⬅️ Позже"]]


async def test_provisioning_failure_shows_the_reason_and_does_not_restart(services, fake_bot, monkeypatch):
    calls = []

    def boom():
        raise ServiceError("обвязка хоста не отработал:\nнет пакета dnsmasq")
    monkeypatch.setattr(services.agent.routing, "routing_provision", boom)
    monkeypatch.setattr(services, "restart_bot", lambda: calls.append("restart"))
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="rt", act="do", key="provision"), services)
    assert calls == [], "перезапуск после неудачи не нужен"
    said = [s[1] for s in nav.sent if s[0] == "answer"]
    assert said and "РФ-доступ не развёрнут" in said[-1] and "dnsmasq" in said[-1]


def test_provision_runs_the_scripts_in_order_and_stops_on_the_first_failure(services, monkeypatch, core_inproc):
    """Полуразвёрнутая обвязка хуже отсутствующей: она выглядит рабочей. Шаги
    исполняет служба хоста (подставной хост `core_inproc`); отказ шага — ошибка
    сервиса с его названием и хвостом вывода, настройки не тронуты."""
    written = []
    core_inproc.setup.fail["link"] = Done(1, "awg-quick: не поднялся\n", "СТОП: линк\n")
    monkeypatch.setattr(sh.settings, "set_value", lambda k, v: written.append(k) or [k])
    with pytest.raises(ServiceError, match="^линк до шлюза не отработал:\nawg-quick: не поднялся\nСТОП: линк$"):
        services.routing_provision()
    ran = [" ".join(a) for a in core_inproc.host.commands() if a[0].startswith(SCRIPTS)]
    assert ran[0].endswith("--apply") and "routing-host-setup.sh" in ran[0]
    assert "--install-unit" in ran[1], "обвязка закрепляется от ребута"
    assert "routing-link-setup.sh" in ran[2] and len(ran) == 3
    assert core_inproc.setup.steps == ["unit", "host", "pin", "link"], "dnsmasq уже стоял — пакет не ставится"
    assert written == [], "после отказа шага интерфейс линка в настройки не пишется"


def test_a_failing_host_step_stops_before_the_link(services, monkeypatch, core_inproc):
    core_inproc.setup.fail["host"] = Done(1, "", "СТОП: нет юнита dnsmasq\n")
    monkeypatch.setattr(sh.settings, "set_value", lambda k, v: [k])
    with pytest.raises(ServiceError, match="^обвязка хоста не отработал:\nСТОП: нет юнита dnsmasq$"):
        services.routing_provision()
    assert core_inproc.setup.steps == ["unit", "host"]


def test_provision_installs_dnsmasq_when_only_the_binary_is_present(services, monkeypatch, core_inproc):
    """Пакет dnsmasq-base даёт бинарь без юнита — обвязка на нём честно
    останавливается, и человек оставался с тупиком «СТОП» в выводе."""
    core_inproc.facts.units.clear()
    monkeypatch.setattr(sh.settings, "set_value", lambda k, v: [k])
    services.routing_provision()
    assert ("apt-get", "install", "-y", "--no-install-recommends", "dnsmasq") in core_inproc.host.commands()
    assert core_inproc.setup.steps == ["unit", "apt", "host", "pin", "link"]


def test_provisioning_writes_the_interface_and_enables_the_feature(services, monkeypatch, core_inproc):
    """Финальный эффект развёртывания: интерфейс линка в конфиге и включённая
    функция. Выпади запись — скрипты отработали, хост настроен, а раздел снова
    показывает «обвязка не развёрнута», и кнопки «Назначить шлюз», на которую
    отправляет итоговое сообщение, в нём нет."""
    from awgbot.infra import routing as infra_routing
    written: dict = {}
    invalidated = []

    monkeypatch.setattr(sh.settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    monkeypatch.setattr(infra_routing.selfcheck, "invalidate_self_check",
                        lambda *a, **k: invalidated.append(1))
    assert services.routing_provision() == "link: awglink up", "итог — вывод шага линка"
    assert written["app.routing.gw_interface"] == services._RT_LINK_IF
    assert written["app.routing.enabled"] is True
    assert invalidated, "кэш вердикта не сброшен — функция считалась бы спящей ещё минуту"


@pytest.mark.parametrize("why, words", [("connect", "служба хоста отказала (unavailable, connect)"),
                                        ("absent", "служба хоста отказала (unavailable, absent)")])
def test_an_unreachable_host_service_is_a_service_error_and_writes_nothing(services, monkeypatch, why, words):
    """Служба хоста недоступна — та же ошибка сервиса, что у отказавшего шага:
    экран показывает причину с кнопкой «назад», настройки не тронуты."""
    from awgbot.infra import coreclient
    from awgbot.proto.errors import RemoteError
    written = []

    def refuse(*a, **k):
        raise RemoteError("unavailable", {"why": why}, via="core")
    monkeypatch.setattr(coreclient, "route", lambda: type("X", (), {"provision": refuse})())
    monkeypatch.setattr(sh.settings, "set_value", lambda k, v: written.append(k) or [k])
    with pytest.raises(ServiceError) as ei:
        services.routing_provision()
    assert str(ei.value) == f"развёртывание обвязки: {words}" and written == []


async def test_the_button_waits_for_the_job_and_shows_its_outcome(services, fake_bot, monkeypatch, core_inproc):
    """Кнопка ведёт себя как прежде: обработчик ждёт итога всё время работы
    шагов (сервис — в рабочем потоке) и сообщает его тем же сообщением — здесь
    весь путь от колбэка до службы хоста, без подмены сервиса."""
    from awgbot.infra import corejob
    monkeypatch.setattr(corejob, "POLL_S", 0)
    monkeypatch.setattr(sh.settings, "set_value", lambda k, v: [k])
    cb, nav = _acb(fake_bot)
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key="provision"), services)
    assert cb.answers == [("Разворачиваю…", False)]
    done = [s for s in nav.sent if s[0] == "answer"]
    assert done and done[-1][1].startswith("✅ РФ-доступ развёрнут на сервере") and "link: awglink up" in done[-1][1]
    core_inproc.setup.fail["pin"] = Done(1, "", "systemctl enable: отказ\n")
    cb, nav = _acb(fake_bot)
    await sh.routing_action(cb, SetCB(sec="rt", act="do", key="provision"), services)
    said = [s[1] for s in nav.sent if s[0] == "answer"]
    assert said and "РФ-доступ не развёрнут" in said[-1] and "закрепление обвязки от ребута не отработал" in said[-1]
    assert "systemctl enable: отказ" in said[-1]


def test_the_guest_refuses_provisioning_before_the_host_service(services, monkeypatch, core_inproc):
    from awgbot.domain.services.reserve import guest
    assert "routing_provision" in guest.HOST_ONLY
    monkeypatch.setattr(config, "GUEST", True)
    assert services.guest_install_refusals() == []
    with pytest.raises(ServiceError, match=guest.GUEST_REFUSED):
        services.routing_provision()
    assert core_inproc.calls == [] and core_inproc.host.events == []


def test_provisioned_flag_reads_the_config(services, monkeypatch):
    monkeypatch.setattr(sh.settings, "get", lambda k, d=None: "" if k.endswith("gw_interface") else d)
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "")
    assert services.routing_provisioned() is False
    monkeypatch.setattr(sh.settings, "get", lambda k, d=None: "awglink" if k.endswith("gw_interface") else d)
    assert services.routing_provisioned() is True
