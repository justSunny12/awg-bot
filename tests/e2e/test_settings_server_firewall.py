"""
Разделы «🖥 Сервер AWG» и «🛡 SSH-доступ» в настройках (docs/ROADMAP.md, п.8).

Это то, что раньше спрашивал установщик и делал CLI. Правки уезжают в новые
ссылки, а включение фильтра может запереть SSH — оба экрана обязаны говорить
об этом прямо и проверять ввод до записи.

Экраны разделов, подготовки переезда, резолвера и порта SSH в снятых
состояниях сверяет эталон (adm.set.srv*, adm.set.fw*, adm.set.dns*,
adm.set.mig_prep*, adm.set.svc*), в том числе отказы nft и sshd, кнопки
проверки входа из терминала, устаревший список и предупреждения раздела; здесь — проверка
ввода, побочные эффекты и порядок обработчиков.
"""
from __future__ import annotations

import pytest

from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settings as sh
from awgbot.bot.handlers import settingscore as core
from awgbot.common import config, settings
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


# ── сервер ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw, ok", [
    ("203.0.113.10", True), ("vpn.example.org", True),
    ("не адрес", False), ("", False), ("10.8.1.300", False),
])
def test_server_host_is_validated_before_it_reaches_a_link(raw, ok):
    valid, err = core._validate_server_value("app.network.server_host", raw)
    assert valid is ok
    assert valid or err


def test_dns_accepts_one_or_two_addresses():
    v = core._validate_server_value
    assert v("app.client_config.dns1", "10.8.1.1")[0]
    assert v("app.client_config.dns1", "10.8.1.1, 1.1.1.1")[0]
    assert not v("app.client_config.dns1", "1.1.1.1 1.0.0.1 8.8.8.8")[0]
    assert not v("app.client_config.dns1", "резолвер")[0]


async def test_single_dns_is_written_to_both_fields(services, fake_bot, monkeypatch):
    """Публичный адрес вторым номером вернул бы утечку резолва мимо dnsmasq:
    стеки опрашивают список не строго по порядку."""
    written: dict = {}
    monkeypatch.setattr(settings, "set_value", lambda k, v: written.__setitem__(k, v) or [k])
    monkeypatch.setattr(services, "server_screen", lambda: {
        "host": "h", "name": "n", "dns": "10.8.1.1", "mtu": 1376, "keepalive": "25",
        "iface": "awg0", "port": 1, "subnet": "s", "kernel": "", "generation": 1})
    st = FakeState()
    await st.update_data(key="app.client_config.dns1", sec="srv")
    msg = FakeMessage(text="10.8.1.1", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await sh.receive_value(msg, st, services)
    assert written["app.client_config.dns1"] == "10.8.1.1"
    assert written["app.client_config.dns2"] == "10.8.1.1"


async def test_a_refused_dns1_write_rolls_dns2_back(services, fake_bot, monkeypatch):
    """Две записи DNS — одна операция: dns2 записан, dns1 отказан → dns2
    возвращён к прежнему, пара не остаётся разнородной (прежде dns2 писался
    вне try и оставался новым при отказе dns1)."""
    written: dict = {"app.client_config.dns1": "1.1.1.1", "app.client_config.dns2": "1.0.0.1"}
    real_get = settings.get
    monkeypatch.setattr(settings, "get", lambda k, d=None: written.get(k, real_get(k, d)))

    def set_value(k, v):
        if k == "app.client_config.dns1":
            raise settings.SettingsWriteError("диск только для чтения")
        written[k] = v
        return [k]
    monkeypatch.setattr(settings, "set_value", set_value)
    monkeypatch.setattr(services, "server_screen", lambda: {
        "host": "h", "name": "n", "dns": "1.1.1.1", "mtu": 1376, "keepalive": "25",
        "iface": "awg0", "port": 1, "subnet": "s", "kernel": "", "generation": 1})
    st = FakeState()
    await st.update_data(key="app.client_config.dns1", sec="srv")
    msg = FakeMessage(text="10.8.1.1, 10.8.1.2", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await sh.receive_value(msg, st, services)
    assert written["app.client_config.dns2"] == "1.0.0.1", "dns2 остался новым при отказе dns1"
    assert written["app.client_config.dns1"] == "1.1.1.1"
    answers = [s[1] for s in msg.sent if s[0] == "answer"]
    assert answers and "Не сохранено" in answers[-1], answers


# ── файервол ─────────────────────────────────────────────────────────────────

def _fw(**kw):
    base = {"enabled": False, "present": True, "trial": 0, "ufw": False,
            "ssh_port": 22, "allow": [], "raw_allow": [], "unresolved": [],
            "admin_ips": ["10.8.1.2"], "nat": True}
    base.update(kw)
    return base


async def test_enable_applies_at_once_without_a_check(services, fake_bot, monkeypatch):
    """Из чата — сразу, без проверки входа и без «подтверди»: чат от SSH не
    зависит, и выключается фильтр той же кнопкой."""
    calls = []
    monkeypatch.setattr(services, "firewall_enable", lambda: calls.append("on"))
    monkeypatch.setattr(services, "firewall_trial_confirm", lambda trial_id=0: calls.append("confirm"))
    monkeypatch.setattr(services, "firewall_screen", lambda: _fw(enabled=True, raw_allow=["203.0.113.7"]))
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="on"), services)
    assert calls == ["on"], "фильтр не включён, включён дважды или включение что-то подтвердило"
    assert cb.answers == [(texts.FIREWALL_ON_ALERT, True)], cb.answers


# ── кнопки под сообщением проверки входа: «Подтвердить» и «Откатить сейчас» ─

def _trial_act(monkeypatch, services, key, done):
    """Подменить действие кнопки ответом сервиса; вернуть список номеров с кнопок."""
    seen: list = []
    name = "firewall_trial_confirm" if key == "confirm" else "firewall_trial_rollback"
    monkeypatch.setattr(services, name, lambda trial_id=0: seen.append(trial_id) or dict(done))
    monkeypatch.setattr(services, "firewall_screen", lambda: pytest.fail("сообщение проверки стало экраном раздела"))
    return seen


def _labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


_OUTCOME = "<b>Изменён список адресов, которым разрешён SSH-доступ к серверу (SSH, user: admin)</b>"


@pytest.mark.parametrize("key, toast", [("confirm", "Изменения подтверждены"), ("rollback", "Изменения отменены")])
async def test_a_trial_button_with_a_fresh_outcome_sends_it_with_sound_and_drops_the_check(
        services, fake_bot, monkeypatch, key, toast):
    """Итог, о котором ещё не сообщали, — новым сообщением (правка в Telegram
    беззвучна, и администратор не заметил бы, что фильтр включён или откатан);
    сообщение проверки уходит — под ним не остаётся кнопок к тому, чего нет."""
    seen = _trial_act(monkeypatch, services, key, {"loud": True, "toast": toast, "text": _OUTCOME})
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key=key, val="3"), services)
    assert seen == [3], "номер проверки с кнопки не дошёл до сервиса"
    assert cb.answers == [(toast, False)], cb.answers
    (kind, text, markup), = nav.sent
    assert kind == "answer" and text == _OUTCOME, nav.sent
    assert _labels(markup) == ["Скрыть"], "под итогом — только «Скрыть»"
    assert nav.deleted, "сообщение проверки с кнопками осталось в чате"


@pytest.mark.parametrize("key", ["confirm", "rollback"])
async def test_a_trial_button_after_a_reported_end_quietly_edits_the_message(services, fake_bot, monkeypatch, key):
    """Итог уже приходил (подтвердили или откатили в терминале): второй раз со
    звуком — ложная тревога. Сообщение тихо правится итогом, ничего не шлётся."""
    _trial_act(monkeypatch, services, key, {"loud": False, "toast": "Проверка входа уже завершена", "text": _OUTCOME})
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key=key, val="3"), services)
    (kind, text, markup), = nav.sent
    assert kind == "edit_text" and text == _OUTCOME and _labels(markup) == ["Скрыть"], nav.sent
    assert not nav.deleted and cb.answers == [("Проверка входа уже завершена", False)]


@pytest.mark.parametrize("key", ["confirm", "rollback"])
async def test_a_trial_button_without_an_outcome_leaves_only_hide(services, fake_bot, monkeypatch, key):
    """Кнопка под сообщением прежнего выпуска (без номера): действия за ней нет —
    кнопки сменяются на «Скрыть», текст сообщения не трогается."""
    seen = _trial_act(monkeypatch, services, key, {"loud": False, "toast": "Проверка входа уже завершена", "text": ""})
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key=key), services)
    assert seen == [0], "кнопка без номера дошла до сервиса с номером"
    assert nav.sent == [] and not nav.deleted, nav.sent
    assert ("edit_reply_markup", ADMIN) in fake_bot.records, "кнопки прежнего выпуска остались под сообщением"


async def test_a_check_message_that_cannot_be_deleted_becomes_the_outcome(services, fake_bot, monkeypatch):
    """Сообщение старше двух суток Telegram удалить не даёт: хотя бы его кнопки
    должны смениться итогом, иначе «Подтвердить» висит под закрытой проверкой."""
    _trial_act(monkeypatch, services, "confirm", {"loud": True, "toast": "Изменения подтверждены", "text": _OUTCOME})
    cb, nav = _acb(fake_bot)

    async def no_delete():
        raise RuntimeError("message can't be deleted")
    nav.delete = no_delete
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="confirm", val="3"), services)
    assert [s[0] for s in nav.sent] == ["answer", "edit_text"], nav.sent
    assert nav.sent[1][1] == _OUTCOME and _labels(nav.sent[1][2]) == ["Скрыть"]


async def test_a_refused_confirm_shows_the_reason_and_keeps_the_check_message(services, fake_bot, monkeypatch):
    """Core не принял таблицу при подтверждении: проверка идёт дальше, и
    подтверждение можно повторить. Человек должен увидеть причину, а сообщение
    проверки — остаться с «Подтвердить» и «Откатить»: подмени его экран
    раздела, повторить из чата было бы нечем, а итог такта по сроку убрал бы
    уже экран раздела."""
    from awgbot.domain.services import ServiceError

    def refuse(trial_id=0):
        raise ServiceError("таблица файервола: служба хоста не отвечает")
    monkeypatch.setattr(services, "firewall_trial_confirm", refuse)
    monkeypatch.setattr(services, "firewall_screen", lambda: _fw(enabled=False, trial=120))
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="confirm", val="3"), services)
    assert len(cb.answers) == 1 and cb.answers[0][1] is True and "не отвечает" in cb.answers[0][0], cb.answers
    assert nav.sent == [] and not nav.deleted, \
        f"сообщение проверки подменено экраном раздела — кнопок подтверждения больше нет: {nav.sent}"


async def test_adding_a_bad_address_is_refused_without_writing(services, fake_bot, monkeypatch):
    """Отказ «не адрес» (снимок adm.set.fw.add.bad) оставляет ввод открытым."""
    from awgbot.domain.services import ServiceError
    seen = []

    def add(raw):
        seen.append(raw)
        raise ServiceError("«мусор» не адрес, не подсеть и не имя")
    monkeypatch.setattr(services, "firewall_allow_add", add)
    st = FakeState()
    await st.update_data(key="app.firewall.ssh_allow", sec="fw")
    msg = FakeMessage(text="мусор", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await sh.receive_value(msg, st, services)
    assert seen == ["мусор"]
    assert await st.get_data(), "ввод остаётся открытым — можно поправить, не начиная заново"

# ── остальные ветки действий файервола ───────────────────────────────────────

async def test_removing_an_address_by_its_number(services, fake_bot, monkeypatch):
    """В кнопке номер записи, а не адрес: двоеточие IPv6 ломало упаковку. Номер
    обязан разрешаться в тот же адрес, что показан в списке."""
    removed: list = []
    monkeypatch.setattr(services, "firewall_screen",
                        lambda: _fw(raw_allow=["203.0.113.7", "2001:db8::1"]))
    monkeypatch.setattr(services, "firewall_allow_remove", lambda e: removed.append(e))
    cb, nav = _acb(fake_bot)
    tag = kb.entry_tag("2001:db8::1")
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="del", val=f"1.{tag}"), services)
    assert removed == ["2001:db8::1"]


async def test_stale_list_does_not_remove_a_neighbour(services, fake_bot, monkeypatch):
    """Список изменился с момента отрисовки — номер указывает уже на другого.
    Удалить соседа молча хуже, чем отказаться (отказ — снимок
    adm.set.fw.del.stale)."""
    removed: list = []
    monkeypatch.setattr(services, "firewall_screen", lambda: _fw(raw_allow=["203.0.113.7"]))
    monkeypatch.setattr(services, "firewall_allow_remove", lambda e: removed.append(e))
    for val in ("5", "0", "0.deadbeef"):          # вне списка, без метки, чужая метка
        cb, nav = _acb(fake_bot)
        await sh.do_action(cb, SetCB(sec="fw", act="do", key="del", val=val), services)
        assert removed == [], val


# ── переезд из раздела «Сервер AWG» ─────────────────────────────────────────

async def test_prepare_runs_and_offers_a_restart(services, fake_bot, monkeypatch):
    """Подготовка поднимает интерфейс, а бот не перезапускается сам — только
    по кнопке (итог с кнопками — снимок adm.set.mig_prep.go)."""
    calls: list = []
    monkeypatch.setattr(services, "migration_prepare",
                        lambda port=None: calls.append(port) or
                        {"iface": "awg1", "subnet": "10.9.1.0/24", "port": "443"})
    monkeypatch.setattr(services, "set_restart_wait", lambda c, m: calls.append("wait"))
    monkeypatch.setattr(services, "restart_bot", lambda: calls.append("restart"))
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="mig_prep", act="do", key="go", val="443"), services)
    assert calls == [443], "перезапуск — только по кнопке"


async def test_prepare_failure_does_not_restart(services, fake_bot, monkeypatch):
    """Отказ подготовки — без перезапуска (текст — снимок adm.set.mig_prep.go.fail)."""
    calls: list = []

    def boom(port=None):
        raise RuntimeError("порт 443 занят")
    monkeypatch.setattr(services, "migration_prepare", boom)
    monkeypatch.setattr(services, "restart_bot", lambda: calls.append("restart"))
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="mig_prep", act="do", key="go"), services)
    assert calls == [], "после отказа бот перезапущен"


# ── свой DNS-резолвер из раздела «Сервер AWG» ────────────────────────────────

def _srv(private_dns: dict, blocked: str = "") -> dict:
    return {"host": "vpn.example.org", "name": "Сервер 1", "dns": "1.1.1.1, 1.0.0.1",
            "mtu": 1376, "keepalive": "25-35", "iface": "awg0", "port": 51820,
            "port_conf": 51820, "subnet": "10.8.1.0/24", "kernel": "v3.1.20260906",
            "generation": 1, "migration_blocked": blocked, "private_dns": private_dns}


@pytest.mark.parametrize("key, decision", [("later", "pending"), ("never", "dismissed")])
async def test_later_and_never_record_the_decision(services, fake_bot, monkeypatch, key, decision):
    """Выбор записан: «при переезде» исполнит следующий переезд, «не нужно»
    гасит предложение. Экраны после выбора — снимки adm.set.dns.later/never."""
    cb, _ = _acb(fake_bot)
    await sh.private_dns_action(cb, SetCB(sec="dns", act="do", key=key), services, FakeState())
    assert services.private_dns_decision() == decision, "решение о резолвере не записано"


async def test_now_records_pending_before_the_migration_preparation(services, fake_bot, monkeypatch):
    """«Переехать сейчас» записывает решение до подготовки: переезд, поднятый
    с этого экрана, выдаст конфиги уже со своим резолвером. Экран подготовки —
    снимок adm.set.dns.now."""
    monkeypatch.setattr(services, "migration_blocked_reason", lambda: "")
    monkeypatch.setattr(services, "migration_prepare_data", lambda want_port=0: {
        "iface": "awg0", "port": 45871, "subnet": "10.8.1.0/24", "clients": 1, "devices": 2,
        "want_port": want_port, "private_dns": True, "blocked": ""})
    cb, nav = _acb(fake_bot)
    await sh.private_dns_action(cb, SetCB(sec="dns", act="do", key="now"), services, FakeState())
    assert services.private_dns_decision() == "pending", "решение о резолвере не записано"
    assert any(s[0] == "edit_text" for s in nav.sent), "подготовка переезда не открылась"


async def test_now_while_a_migration_runs_explains_and_stays(services, fake_bot, monkeypatch):
    """Переезд идёт — решение всё равно записано (объяснение — снимок
    adm.set.dns.now.blocked)."""
    monkeypatch.setattr(services, "migration_blocked_reason", lambda: "идёт переезд")
    monkeypatch.setattr(services, "server_screen", lambda: _srv(
        {"mode": "public", "dns1": "1.1.1.1", "dns2": "1.0.0.1", "target": "10.8.1.1",
         "decision": "pending"}, blocked="идёт переезд"))
    cb, nav = _acb(fake_bot)
    await sh.private_dns_action(cb, SetCB(sec="dns", act="do", key="now"), services, FakeState())
    assert services.private_dns_decision() == "pending", "решение записано — исполнит идущий/следующий переезд"


def test_dns_handler_is_registered_before_the_generic_do_action():
    order = [h.callback.__name__ for h in sh.router.callback_query.handlers]
    assert order.index("private_dns_action") < order.index("do_action")


# ── порт SSH ─────────────────────────────────────────────────────────────────
# Обработчики порта — над клиентом агента: зовутся обвязкой переведённого обработчика (Thin), раздел
# и смену отдают тела модулей агента (фильтр, порт sshd, его владелец), подменённые до сборки клиента.

def _port_host(services, monkeypatch, *, busy=lambda port: "", change=lambda port: 22, **fw):
    """Раздел «🛡 SSH-доступ» ответами модулей агента и обвязка обработчика от администратора."""
    from awgbot.proto.types import Port
    from tests.botagent import Thin
    from tests.screens.shots_admin_common import _FwHost
    host = _FwHost(**fw)
    agent = services.agent
    monkeypatch.setattr(agent.firewall, "state", host.fw_state)
    monkeypatch.setattr(agent.sshaccess, "port", host.ssh_port)
    monkeypatch.setattr(agent.sshaccess, "owner", host.ssh_owner)
    monkeypatch.setattr(agent.sshaccess, "port_busy", busy)
    monkeypatch.setattr(agent.sshaccess, "port_change", lambda port: Port(change(int(port))))
    services.ensure_admin_client()                # администратор установки — участник с ролью, как после старта
    return host, Thin(services, ADMIN, role="admin")


async def test_port_button_opens_the_port_input(services, fake_bot, monkeypatch):
    """«🅿️ Порт» открывает ввод именно порта: следующее сообщение разбирается
    как порт SSH. Кнопка и приглашение — снимки adm.set.fw, adm.set.fw.port."""
    from awgbot.bot.states import SshPort
    _host, thin = _port_host(services, monkeypatch)
    cb, _ = _acb(fake_bot)
    st = FakeState()
    await thin(sh.ssh_port_ask, cb, st)
    assert await st.get_state() == SshPort.value.state, "ввод порта не открыт"


async def test_busy_port_is_refused_with_retry_and_back(services, fake_bot, monkeypatch):
    """Занятый порт — отказ финишером, а не переспрос: ввод закрыт, порт не
    менялся. Текст с именем процесса и кнопки — снимок adm.set.fw.port.busy."""
    changed = []
    _host, thin = _port_host(services, monkeypatch, busy=lambda port: "nginx", change=lambda p: changed.append(p) or 22)
    st = FakeState()
    await st.set_state("SshPort:value")
    msg = FakeMessage(text="8443", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await thin(sh.ssh_port_received, msg, st)
    assert not changed, "занятый порт всё-таки применён"
    assert await st.get_state() is None, "ввод остался открытым после отказа"


async def test_finisher_buttons_reopen_the_prompt_or_the_section(services, fake_bot, monkeypatch):
    """Кнопка финишера: «Другой порт» снова открывает ввод порта (финишер с
    «Скрыть» и приглашение — снимок adm.set.fw.port.retry); «Назад» — ввод
    закрыт (раздел новым сообщением — снимок adm.set.fw.port.back)."""
    from awgbot.bot.states import SshPort
    _host, thin = _port_host(services, monkeypatch)
    cb, nav = _acb(fake_bot)
    st = FakeState()
    await thin(sh.ssh_port_finisher_action, cb, SetCB(sec="fw", act="do", key="port_retry"), st)
    assert await st.get_state() == SshPort.value.state, "«Другой порт» не открыл ввод"
    data = await st.get_data()
    # новое приглашение запомнено: переспрос несёт «✖️ Отмена» и снимает её с этого сообщения
    assert data.get("ctx_kind") == "set_fw" and data.get("ask_msg"), data
    cb, nav = _acb(fake_bot)
    st = FakeState()
    await thin(sh.ssh_port_finisher_action, cb, SetCB(sec="fw", act="do", key="port_back"), st)
    assert await st.get_state() is None, "«Назад» оставил ввод порта открытым"


async def test_free_port_is_applied_and_the_input_closes(services, fake_bot, monkeypatch):
    """Свободный порт уходит в sshd ровно один раз, ввод закрыт. Итог первой
    строкой перерисованного раздела — снимок adm.set.fw.port.done."""
    changed = []
    # раздел отдаёт текущий порт: до смены 22, после — новый
    host, thin = _port_host(services, monkeypatch, change=lambda p: changed.append(p) or host.port(p))
    st = FakeState()
    await st.set_state("SshPort:value")
    msg = FakeMessage(text="2222", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await thin(sh.ssh_port_received, msg, st)
    assert changed == [2222], "порт не применён или применён дважды"
    assert await st.get_state() is None, "ввод остался открытым"


async def test_bad_port_is_asked_again(services, fake_bot, monkeypatch):
    """Порт вне 1–65535 — переспрос, ввод открыт (текст — снимок
    adm.set.fw.port.range; отказ sshd — adm.set.fw.port.refused)."""
    _host, thin = _port_host(services, monkeypatch)
    st = FakeState()
    await st.set_state("SshPort:value")
    msg = FakeMessage(text="70000", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await thin(sh.ssh_port_received, msg, st)
    assert await st.get_state() == "SshPort:value", "ввод открыт — можно поправить"


async def test_same_port_is_a_finisher_not_a_refusal(services, fake_bot, monkeypatch):
    """Текущий порт формально «занят» (им же sshd) — но человеку это не
    отказ: закрываем ввод, ни проверки занятости, ни смены не зовём. Финишер
    — снимок adm.set.fw.port.same."""
    touched = []
    _host, thin = _port_host(services, monkeypatch, busy=lambda port: touched.append(("busy", port)) or "sshd",
                             change=lambda p: touched.append(("change", p)) or 22, ssh_port=22)
    st = FakeState()
    await st.set_state("SshPort:value")
    msg = FakeMessage(text="22", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await thin(sh.ssh_port_received, msg, st)
    assert not touched, f"тот же порт задел sshd: {touched}"
    assert await st.get_state() is None, "ввод остался открытым"


async def test_the_port_shown_in_the_prompt_comes_back_as_the_same_port(services, fake_bot, monkeypatch):
    """Текущий порт в приглашении — моноширинным числом, как его вводят:
    отправленный обратно, он разбирается в тот же порт (финишер «тот же», sshd
    не тронут)."""
    import re
    touched = []
    _host, thin = _port_host(services, monkeypatch, busy=lambda port: touched.append(("busy", port)) or "sshd",
                             change=lambda p: touched.append(("change", p)) or 2222, ssh_port=2222, listening=2222)
    cb, nav = _acb(fake_bot)
    st = FakeState()
    await thin(sh.ssh_port_ask, cb, st)
    prompt = next(s[1] for s in reversed(nav.sent) if s[0] == "edit_text")
    m = re.search(r"сейчас <code>(\d+)</code>", prompt)
    assert m, prompt
    msg = FakeMessage(text=m.group(1), chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await thin(sh.ssh_port_received, msg, st)
    assert not touched and await st.get_state() is None, touched
    assert any(texts.ssh_port_same(2222) in str(s[1]) for s in msg.sent), msg.sent


async def test_foreign_owner_refuses_the_port_input(services, fake_bot, monkeypatch):
    """Конфигом sshd владеет другая программа — ввод не открывается (отказ —
    снимок adm.set.fw.port.owner; предупреждения раздела о чужом владельце, о
    расхождении порта sshd и фильтра и о firewalld — adm.set.fw.owner,
    adm.set.fw.drift, adm.set.fw.firewalld)."""
    _host, thin = _port_host(services, monkeypatch, owner="generator", owner_detail="managed by ansible",
                             owner_files=["/etc/ssh/sshd_config"], listening=22, drift=False)
    cb, _ = _acb(fake_bot)
    st = FakeState()
    await thin(sh.ssh_port_ask, cb, st)
    assert await st.get_state() is None, "ввод порта открыт при чужом владельце конфига"


# ── «Откатить сейчас» под сообщением проверки входа ─────────────────────────
# Проверку начинает терминал; core и настройки — подставные (tests/integration/test_fwtrial.py),
# база и сервисы — настоящие.

from tests.integration.test_fwtrial import _age, _start, world  # noqa: E402

__all__ = ["world"]


def _hide_only(markup):
    return [[b.text for b in row] for row in markup.inline_keyboard] == [["Скрыть"]]


@pytest.fixture()
def fwsvc(services, world, monkeypatch):
    monkeypatch.setattr(services, "gateway_transit_links", lambda: [])
    monkeypatch.setattr(services, "_smb_tunnel_follow", lambda: None)
    return services


async def test_rollback_while_the_check_runs_sends_the_outcome_and_removes_the_check(fwsvc, world, fake_bot):
    """Итог — новым сообщением со звуком (правка беззвучна), сообщение проверки
    убирается: под ним не остаётся кнопки отката к тому, чего уже нет."""
    _start(world)
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="rollback", val="1"), fwsvc)
    assert cb.answers == [("Изменения отменены", False)]
    assert world.core.left == 0 and world.store["app.firewall.enabled"] is False
    (kind, text, markup), = nav.sent
    assert kind == "answer" and _hide_only(markup)
    assert text == ("Изменения в списке адресов, которым разрешён SSH-доступ к серверу, <b>не применены</b> — "
                    "отмена из бота\n\nВозвращён доступ со всех адресов"), text
    assert nav.deleted, "сообщение проверки с кнопкой отката осталось"


async def test_rollback_after_confirm_changes_nothing_and_quietly_shows_the_outcome(fwsvc, world, fake_bot):
    """Вход уже подтверждён в терминале — кнопка, нажатая позже, не выключает
    фильтр: сообщение тихо заменяется настоящим итогом."""
    from awgbot.domain import fwtrial
    _start(world)
    fwtrial.confirm(world.db, [])
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="rollback", val="1"), fwsvc)
    assert world.store == {"app.firewall.enabled": True, "app.firewall.ssh_allow": ["203.0.113.7/32"]}, \
        "кнопка после подтверждения тронула настройки"
    assert world.core.ends == 1 and world.core.left == 0
    (kind, text, markup), = nav.sent
    assert kind == "edit_text" and text.startswith("<b>Изменён ") and _hide_only(markup)
    assert not nav.deleted and cb.answers == [("Проверка входа уже завершена", False)]


async def test_the_button_of_a_previous_check_leaves_the_running_one(fwsvc, world, fake_bot):
    from awgbot.domain import fwtrial
    _start(world)
    fwtrial.rollback(world.db, 1)
    _start(world, allow=["198.51.100.9/32"])
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="rollback", val="1"), fwsvc)
    assert fwtrial.current(world.db)["id"] == 2 and world.core.left > 0, "кнопка прошлой проверки откатила новую"
    assert [s[0] for s in nav.sent] == ["edit_text"] and not nav.deleted


async def test_rollback_after_an_unreported_end_is_loud(fwsvc, world, fake_bot):
    """Срок вышел, такт ещё не сказал: итог — новым сообщением, как при откате."""
    _start(world)
    _age(world, past=True)
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="rollback", val="1"), fwsvc)
    assert [s[0] for s in nav.sent] == ["answer"] and "не получено подтверждение" in nav.sent[0][1]
    assert nav.deleted


async def test_a_message_too_old_to_delete_loses_its_buttons(fwsvc, world, fake_bot, monkeypatch):
    _start(world)
    cb, nav = _acb(fake_bot)

    async def refuse():
        raise RuntimeError("message can't be deleted for everyone")
    monkeypatch.setattr(nav, "delete", refuse)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="rollback", val="1"), fwsvc)
    kinds = [s[0] for s in nav.sent]
    assert kinds == ["answer", "edit_text"], kinds
    assert _hide_only(nav.sent[-1][2]), "под неудалённым сообщением осталась кнопка отката"


async def test_a_rollback_button_without_a_number_only_drops_its_buttons(fwsvc, world, fake_bot):
    """Кнопка под сообщением прежнего выпуска (без номера) не откатывает
    проверку, которую ведут из терминала."""
    _start(world)
    cb, nav = _acb(fake_bot)
    await sh.do_action(cb, SetCB(sec="fw", act="do", key="rollback"), fwsvc)
    assert world.core.left > 0
    assert nav.sent == [] and not nav.deleted
    assert ("edit_reply_markup", ADMIN) in fake_bot.records
