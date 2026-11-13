"""
Действия раздела «🛡 SSH-доступ» над клиентом агента: фильтр снаружи, адрес в список и из списка,
кнопки «✅ Подтвердить» и «↩️ Откатить сейчас» под сообщением проверки входа.

Обработчики зовутся обвязкой переведённого обработчика (Thin): раздел и действия отдают тела модуля
фильтра агента, подменённые до сборки клиента; «Откатить сейчас» в конце файла — настоящий модуль
над подставной службой хоста и настройками (tests/integration/test_fwtrial.py). Экраны итогов,
отказов и устаревшего списка сверяет эталон (adm.set.fw*); здесь — что и с каким номером ушло в
агента, что пришло в чат и что осталось под сообщением проверки.

Цена ошибки: итог проверки входа правкой вместо нового сообщения — администратор не услышит, что
фильтр включён или откатан; кнопка прежнего выпуска, дошедшая до агента с номером «идущая, какая
есть», откатит чужую проверку; номер в кнопке «➖», разрешённый по сдвинувшемуся списку, удалит
соседний адрес.
"""
from __future__ import annotations

import pytest

from awgbot.agent.firewall.model import By, RolledBack, Trial, TrialEnd
from awgbot.bot import keyboards as kb
from awgbot.bot import texts
from awgbot.bot.callbacks import SetCB
from awgbot.bot.handlers import settings as sh
from awgbot.bot.texts.refusals import firewall as fwwords
from awgbot.bot.texts.settings.firewall import TRIAL_NONE, trial_end_text
from awgbot.common import config
from awgbot.proto.errors import ApiError
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.fakeagent import MOMENT

pytestmark = pytest.mark.e2e
ADMIN = config.ADMIN_ID
ADDR = "203.0.113.7"


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


def _thin(services, monkeypatch, acts=None, **fw):
    """Раздел ответами модуля фильтра (`_FwHost`), действия `acts` — {операция модуля: тело} — и обвязка
    обработчика от администратора. Подмены — до сборки клиента: диспетчер агента берёт методы при ней."""
    from tests.botagent import Thin
    from tests.screens.shots_admin_common import _FwHost
    host = _FwHost(**fw)
    agent = services.agent
    reads: list[str] = []
    monkeypatch.setattr(agent.firewall, "state", lambda: reads.append("state") or host.fw_state())
    monkeypatch.setattr(agent.sshaccess, "port", host.ssh_port)
    monkeypatch.setattr(agent.sshaccess, "owner", host.ssh_owner)
    for op, body in (acts or {}).items():
        monkeypatch.setattr(agent.firewall, op, body)
    services.ensure_admin_client()                # администратор установки — участник с ролью, как после старта
    return reads, Thin(services, ADMIN, role="admin")


def _refuse(name: str, **data):
    def boom(*_a, **_k):
        raise ApiError(name, data)
    return boom


def _core_down(**more):
    """Отказ службы хоста в ответе модуля: таблица не встала, служба не ответила."""
    return _refuse("unavailable", via="core", op="host_put", code="unavailable", why="", detail="", **more)


def _labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


@pytest.mark.parametrize("key, handler", [("on", "firewall_action"), ("del", "firewall_action"),
                                          ("confirm", "firewall_action"), ("port_retry", "ssh_port_finisher_action"),
                                          ("port_back", "ssh_port_finisher_action")])
def test_the_section_buttons_reach_their_handler_before_the_generic_one(key, handler):
    """Кнопки раздела — у его обработчика, финишер порта — у своего; общий do_action (широкий фильтр)
    их не перехватывает."""
    from tests.e2e.test_settings_layout import _first_matching_handler
    order = [h.callback.__name__ for h in sh.router.callback_query.handlers]
    assert order.index("ssh_port_finisher_action") < order.index("firewall_action") < order.index("do_action")
    assert _first_matching_handler(sh.router, SetCB(sec="fw", act="do", key=key)) == handler


# ── фильтр снаружи ───────────────────────────────────────────────────────────

async def test_enable_applies_at_once_without_a_check(services, fake_bot, monkeypatch):
    """Из чата — сразу, без проверки входа и без «подтверди»: чат от SSH не
    зависит, и выключается фильтр той же кнопкой."""
    calls = []
    _reads, thin = _thin(services, monkeypatch, {"enable": lambda: calls.append("on"),
                                                 "confirm": lambda trial=0: calls.append("confirm")},
                         enabled=True, raw_allow=[ADDR])
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="on"))
    assert calls == ["on"], "фильтр не включён, включён дважды или включение что-то подтвердило"
    assert cb.answers == [(texts.FIREWALL_ON_ALERT, True)], cb.answers
    assert nav.sent and nav.sent[-1][0] == "edit_text", "раздел после включения не перерисован"


async def test_disable_takes_the_filter_off_and_redraws_the_section(services, fake_bot, monkeypatch):
    from awgbot.agent.firewall.model import Off
    calls = []
    _reads, thin = _thin(services, monkeypatch, {"disable": lambda user="": calls.append(user) or Off(trial=None)},
                         enabled=True, present=True, raw_allow=[ADDR], allow=[ADDR])
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="off"))
    assert calls == [""] and cb.answers == [("Фильтр снят", False)], (calls, cb.answers)
    assert nav.sent[-1][0] == "edit_text"


async def test_an_empty_list_refuses_the_filter_with_the_old_words(services, fake_bot, monkeypatch):
    _reads, thin = _thin(services, monkeypatch, {"enable": _refuse("failed", why="no_address")})
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="on"))
    assert cb.answers == [(fwwords.NO_ADDRESS_WORDS, True)], cb.answers
    assert nav.sent[-1][0] == "edit_text", "после отказа раздел не перерисован"


@pytest.mark.parametrize("key, act, prefix", [("on", "enable", ""), ("off", "disable", "Не вышло: ")])
async def test_a_host_refusal_is_said_in_the_host_words(services, fake_bot, monkeypatch, key, act, prefix):
    """Служба хоста таблицу не поставила: у включения — её словами как есть (прежний отказ со словами),
    у выключения — «Не вышло: …» (прежний сбой действия)."""
    _reads, thin = _thin(services, monkeypatch, {act: _core_down()}, raw_allow=[ADDR])
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key=key))
    assert cb.answers == [(prefix + "таблица файервола: служба хоста не отвечает", True)], cb.answers
    assert nav.sent[-1][0] == "edit_text"


async def test_an_unknown_action_is_a_stale_button(services, fake_bot, monkeypatch):
    reads, thin = _thin(services, monkeypatch)
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="чего-то-нет"))
    assert len(cb.answers) == 1 and cb.answers[0][1] is True and nav.sent == [] and reads == []


# ── адрес в список и из списка ───────────────────────────────────────────────

async def _add(services, fake_bot, monkeypatch, text, body):
    seen: list = []

    def add(entries, *_a, **_k):
        seen.append(list(entries))
        return body(entries)
    _reads, thin = _thin(services, monkeypatch, {"allow_add": add})
    st = FakeState()
    await st.update_data(key="app.firewall.ssh_allow", sec="fw")
    msg = FakeMessage(text=text, chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await thin(sh.receive_value, msg, st, services)
    return seen, st, msg


async def test_adding_a_bad_address_is_refused_without_writing(services, fake_bot, monkeypatch):
    """Отказ «не адрес» (снимок adm.set.fw.add.bad) оставляет ввод открытым."""
    def refuse(entries):
        raise ApiError("failed", {"why": "entry", "entry": "мусор", "detail": "не IP, не CIDR и не имя хоста"})
    seen, st, msg = await _add(services, fake_bot, monkeypatch, "мусор", refuse)
    assert seen == [["мусор"]]
    assert await st.get_data(), "ввод остаётся открытым — можно поправить, не начиная заново"
    assert msg.sent[-1][1] == ("⚠️ «мусор» не адрес, не подсеть и не имя (не IP, не CIDR и не имя хоста). "
                               "Попробуй ещё раз"), msg.sent


async def test_addresses_go_to_the_module_once_without_repeats(services, fake_bot, monkeypatch):
    from awgbot.agent.firewall.model import Added
    seen, st, msg = await _add(services, fake_bot, monkeypatch, f"{ADDR}, {ADDR} 198.51.100.0/24",
                               lambda entries: Added(entries=list(entries)))
    assert seen == [[ADDR, "198.51.100.0/24"]]
    assert await st.get_state() is None, "ввод не закрыт после добавления"
    assert ADDR in msg.sent[-1][1], "итог не назвал добавленный адрес"


@pytest.mark.parametrize("text", [",", ", ,"])
async def test_empty_input_is_asked_again_without_the_agent(services, fake_bot, monkeypatch, text):
    seen, st, msg = await _add(services, fake_bot, monkeypatch, text, lambda entries: pytest.fail("дошло до агента"))
    assert seen == [] and await st.get_data()
    assert msg.sent[-1][1] == "⚠️ пусто: жду адрес, подсеть или имя", msg.sent


async def test_an_entry_longer_than_the_contract_is_named_before_the_agent(services, fake_bot, monkeypatch):
    """Запись длиннее предела договора до агента не доходит: бот разбирает её сам и называет теми же
    словами, что прежний слой (запись не адрес и не имя)."""
    from awgbot.bot.screens.firewall import ENTRY_MAX
    long = "a" * (ENTRY_MAX + 1)
    seen, st, msg = await _add(services, fake_bot, monkeypatch, f"{ADDR} {long}",
                               lambda entries: pytest.fail("дошло до агента"))
    assert seen == [] and await st.get_data()
    assert msg.sent[-1][1].startswith(f"⚠️ «{long}» не адрес, не подсеть и не имя (") and \
        msg.sent[-1][1].endswith("). Попробуй ещё раз")


async def test_removing_an_address_by_its_number(services, fake_bot, monkeypatch):
    """В кнопке номер записи, а не адрес: двоеточие IPv6 ломало упаковку. Номер
    обязан разрешаться в тот же адрес, что показан в списке."""
    from awgbot.agent.firewall.model import Removed
    removed: list = []
    _reads, thin = _thin(services, monkeypatch,
                         {"allow_remove": lambda entries, *a, **k: removed.append(list(entries)) or Removed(allow=[], trial=None)},
                         raw_allow=[ADDR, "2001:db8::1"])
    cb, nav = _acb(fake_bot)
    tag = kb.entry_tag("2001:db8::1")
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="del", val=f"1.{tag}"))
    assert removed == [["2001:db8::1"]]
    assert cb.answers == [("2001:db8::1 убран", False)], cb.answers


async def test_stale_list_does_not_remove_a_neighbour(services, fake_bot, monkeypatch):
    """Список изменился с момента отрисовки — номер указывает уже на другого.
    Удалить соседа молча хуже, чем отказаться (отказ — снимок
    adm.set.fw.del.stale)."""
    removed: list = []
    reads, thin = _thin(services, monkeypatch, {"allow_remove": lambda entries, *a, **k: removed.append(entries)},
                        raw_allow=[ADDR])
    for val in ("5", "0", "0.deadbeef"):          # вне списка, без метки, чужая метка
        reads.clear()
        cb, nav = _acb(fake_bot)
        await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="del", val=val))
        assert removed == [], val
        assert reads == ["state"], "раздел после отказа — тем же чтением, без второго"


async def test_an_address_already_gone_reads_as_removed(services, fake_bot, monkeypatch):
    """Адреса в списке уже нет (убрали между показом и нажатием): модуль отказывает до правки, а итог
    для человека тот же, что у снятого, — как прежде."""
    _reads, thin = _thin(services, monkeypatch, {"allow_remove": _refuse("failed", why="absent")}, raw_allow=[ADDR])
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="del", val=f"0.{kb.entry_tag(ADDR)}"))
    assert cb.answers == [(f"{ADDR} убран", False)], cb.answers
    assert nav.sent[-1][0] == "edit_text"


async def test_the_last_address_under_the_filter_is_kept_with_the_old_words(services, fake_bot, monkeypatch):
    _reads, thin = _thin(services, monkeypatch, {"allow_remove": _refuse("failed", why="last_address")},
                         enabled=True, present=True, raw_allow=[ADDR], allow=[ADDR])
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="del", val=f"0.{kb.entry_tag(ADDR)}"))
    assert cb.answers == [(fwwords.LAST_ADDRESS_WORDS, True)], cb.answers


# ── кнопки под сообщением проверки входа: «Подтвердить» и «Откатить сейчас» ─

TRIAL = Trial(id=3, kind="on", allow=[ADDR], was=None, seconds=180, until=MOMENT,
              by=By(channel="terminal", user="admin"), msg=0)


def _end(outcome: str, ended_by: str | None = None) -> TrialEnd:
    return TrialEnd(id=3, outcome=outcome, kind="on", allow=[ADDR], was=None, now=None,
                    by=By(channel="terminal", user="admin"),
                    ended_by=By(channel=ended_by, user="") if ended_by else None, msg=0, told=False, until=MOMENT)


def _trial_acts(seen: list, *, live: Trial | None = TRIAL, last: TrialEnd | None = None,
                end: TrialEnd | None = None, rolled: RolledBack | None = None) -> dict:
    """Тела модуля под кнопками проверки: идущая проверка, последний итог, ответы подтверждения и отката;
    номера с кнопок — в `seen`."""
    def confirm(trial=0):
        seen.append(("confirm", trial))
        return end

    def rollback(trial=0, user=""):
        seen.append(("rollback", trial))
        return rolled
    return {"trial": lambda: seen.append("trial") or live, "last": lambda: seen.append("last") or last,
            "confirm": confirm, "rollback": rollback}


@pytest.mark.parametrize("key, toast", [("confirm", "Изменения подтверждены"), ("rollback", "Изменения отменены")])
async def test_a_trial_button_with_a_fresh_outcome_sends_it_with_sound_and_drops_the_check(
        services, fake_bot, monkeypatch, key, toast):
    """Итог, о котором ещё не сообщали, — новым сообщением (правка в Telegram
    беззвучна, и администратор не заметил бы, что фильтр включён или откатан);
    сообщение проверки уходит — под ним не остаётся кнопок к тому, чего нет."""
    seen: list = []
    end = _end("confirmed") if key == "confirm" else _end("rolled", "chat")
    reads, thin = _thin(services, monkeypatch, _trial_acts(seen, end=end, rolled=RolledBack(end=end, fresh=True)))
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key=key, val="3"))
    assert (key, 3) in seen, "номер проверки с кнопки не дошёл до агента"
    assert cb.answers == [(toast, False)], cb.answers
    (kind, text, markup), = nav.sent
    assert kind == "answer" and text == trial_end_text(end), nav.sent
    assert _labels(markup) == ["Скрыть"], "под итогом — только «Скрыть»"
    assert nav.deleted, "сообщение проверки с кнопками осталось в чате"
    assert reads == [], "сообщение проверки стало экраном раздела"


@pytest.mark.parametrize("key", ["confirm", "rollback"])
async def test_a_trial_button_after_a_reported_end_quietly_edits_the_message(services, fake_bot, monkeypatch, key):
    """Итог уже приходил (подтвердили или откатили в терминале): второй раз со
    звуком — ложная тревога. Сообщение тихо правится итогом, ничего не шлётся."""
    seen: list = []
    done = _end("confirmed")
    _reads, thin = _thin(services, monkeypatch,
                         _trial_acts(seen, live=None, last=done, rolled=RolledBack(end=done, fresh=False)))
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key=key, val="3"))
    (kind, text, markup), = nav.sent
    assert kind == "edit_text" and text == trial_end_text(done) and _labels(markup) == ["Скрыть"], nav.sent
    assert not nav.deleted and cb.answers == [("Проверка входа уже завершена", False)]
    assert ("confirm", 3) not in seen, "подтверждена проверка, которая уже не идёт"


@pytest.mark.parametrize("key", ["confirm", "rollback"])
async def test_a_trial_button_without_an_outcome_leaves_only_hide(services, fake_bot, monkeypatch, key):
    """Кнопка под сообщением прежнего выпуска (без номера): действия за ней нет —
    кнопки сменяются на «Скрыть», текст сообщения не трогается."""
    seen: list = []
    _reads, thin = _thin(services, monkeypatch, _trial_acts(seen, end=_end("confirmed")))
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key=key))
    assert seen == [], "кнопка без номера дошла до агента («идущая, какая есть»)"
    assert nav.sent == [] and not nav.deleted, nav.sent
    assert ("edit_reply_markup", ADMIN) in fake_bot.records, "кнопки прежнего выпуска остались под сообщением"


async def test_a_check_message_that_cannot_be_deleted_becomes_the_outcome(services, fake_bot, monkeypatch):
    """Сообщение старше двух суток Telegram удалить не даёт: хотя бы его кнопки
    должны смениться итогом, иначе «Подтвердить» висит под закрытой проверкой."""
    end = _end("confirmed")
    _reads, thin = _thin(services, monkeypatch, _trial_acts([], end=end))
    cb, nav = _acb(fake_bot)

    async def no_delete():
        raise RuntimeError("message can't be deleted")
    nav.delete = no_delete
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="confirm", val="3"))
    assert [s[0] for s in nav.sent] == ["answer", "edit_text"], nav.sent
    assert nav.sent[1][1] == trial_end_text(end) and _labels(nav.sent[1][2]) == ["Скрыть"]


async def test_a_refused_confirm_shows_the_reason_and_keeps_the_check_message(services, fake_bot, monkeypatch):
    """Core не принял таблицу при подтверждении: проверка идёт дальше, и
    подтверждение можно повторить. Человек должен увидеть причину, а сообщение
    проверки — остаться с «Подтвердить» и «Откатить»: подмени его экран
    раздела, повторить из чата было бы нечем, а итог такта по сроку убрал бы
    уже экран раздела."""
    acts = _trial_acts([])
    acts["confirm"] = _refuse("failed", why="not_accepted", op="host_put", code="unavailable", host_why="", detail="")
    _reads, thin = _thin(services, monkeypatch, acts, trial=120)
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="confirm", val="3"))
    assert cb.answers == [("таблица файервола: служба хоста не отвечает", True)], cb.answers
    assert nav.sent == [] and not nav.deleted, \
        f"сообщение проверки подменено экраном раздела — кнопок подтверждения больше нет: {nav.sent}"


async def test_a_confirm_that_lost_the_race_shows_how_the_check_ended(services, fake_bot, monkeypatch):
    """Проверка кончилась между чтением и подтверждением (её закрыл такт): ничего не подтверждено,
    сообщение тихо правится её настоящим итогом."""
    seen: list = []
    acts = _trial_acts(seen, last=_end("cut"))
    acts["confirm"] = _refuse("failed", why="trial_gone", outcome="cut")
    _reads, thin = _thin(services, monkeypatch, acts)
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="confirm", val="3"))
    (kind, text, _markup), = nav.sent
    assert kind == "edit_text" and text == trial_end_text(_end("cut")) and not nav.deleted, nav.sent
    assert cb.answers == [("Проверка входа уже завершена", False)]
    assert seen.count("last") == 2, "итог после проигранной гонки не перечитан"


async def test_a_rollback_without_any_check_says_there_is_none(services, fake_bot, monkeypatch):
    acts = _trial_acts([])
    acts["rollback"] = _refuse("failed", why="trial_gone")
    _reads, thin = _thin(services, monkeypatch, acts)
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="rollback", val="3"))
    (kind, text, _markup), = nav.sent
    assert kind == "edit_text" and text == TRIAL_NONE and not nav.deleted, nav.sent


async def test_a_refused_rollback_keeps_the_check_message(services, fake_bot, monkeypatch):
    acts = _trial_acts([])
    acts["rollback"] = _core_down()
    _reads, thin = _thin(services, monkeypatch, acts)
    cb, nav = _acb(fake_bot)
    await thin(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="rollback", val="3"))
    assert cb.answers == [("Не вышло: таблица файервола: служба хоста не отвечает", True)], cb.answers
    assert nav.sent == [] and not nav.deleted


# ── «Откатить сейчас» под сообщением проверки входа ─────────────────────────
# Проверку начинает терминал; core и настройки — подставные (tests/integration/test_fwtrial.py),
# база, сервисы и модуль фильтра агента — настоящие.

from tests.integration.test_fwtrial import _age, _start, world  # noqa: E402

__all__ = ["world"]


def _hide_only(markup):
    return [[b.text for b in row] for row in markup.inline_keyboard] == [["Скрыть"]]


@pytest.fixture()
def fwsvc(services, world, monkeypatch):
    from tests.botagent import Thin
    monkeypatch.setattr(services, "gateway_transit_links", lambda: [])
    monkeypatch.setattr(services, "_smb_tunnel_follow", lambda: None)
    services.ensure_admin_client()
    return Thin(services, ADMIN, role="admin")


async def test_rollback_while_the_check_runs_sends_the_outcome_and_removes_the_check(fwsvc, world, fake_bot):
    """Итог — новым сообщением со звуком (правка беззвучна), сообщение проверки
    убирается: под ним не остаётся кнопки отката к тому, чего уже нет."""
    _start(world)
    cb, nav = _acb(fake_bot)
    await fwsvc(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="rollback", val="1"))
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
    await fwsvc(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="rollback", val="1"))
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
    await fwsvc(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="rollback", val="1"))
    assert fwtrial.current(world.db)["id"] == 2 and world.core.left > 0, "кнопка прошлой проверки откатила новую"
    assert [s[0] for s in nav.sent] == ["edit_text"] and not nav.deleted


async def test_rollback_after_an_unreported_end_is_loud(fwsvc, world, fake_bot):
    """Срок вышел, такт ещё не сказал: итог — новым сообщением, как при откате."""
    _start(world)
    _age(world, past=True)
    cb, nav = _acb(fake_bot)
    await fwsvc(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="rollback", val="1"))
    assert [s[0] for s in nav.sent] == ["answer"] and "не получено подтверждение" in nav.sent[0][1]
    assert nav.deleted


async def test_a_message_too_old_to_delete_loses_its_buttons(fwsvc, world, fake_bot, monkeypatch):
    _start(world)
    cb, nav = _acb(fake_bot)

    async def refuse():
        raise RuntimeError("message can't be deleted for everyone")
    monkeypatch.setattr(nav, "delete", refuse)
    await fwsvc(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="rollback", val="1"))
    kinds = [s[0] for s in nav.sent]
    assert kinds == ["answer", "edit_text"], kinds
    assert _hide_only(nav.sent[-1][2]), "под неудалённым сообщением осталась кнопка отката"


async def test_a_rollback_button_without_a_number_only_drops_its_buttons(fwsvc, world, fake_bot):
    """Кнопка под сообщением прежнего выпуска (без номера) не откатывает
    проверку, которую ведут из терминала."""
    _start(world)
    cb, nav = _acb(fake_bot)
    await fwsvc(sh.firewall_action, cb, SetCB(sec="fw", act="do", key="rollback"))
    assert world.core.left > 0
    assert nav.sent == [] and not nav.deleted
    assert ("edit_reply_markup", ADMIN) in fake_bot.records
