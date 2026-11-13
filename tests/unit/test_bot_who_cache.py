"""Память «кто это» — у бота, сброс — точкой агента «состав доступа изменился».

Бот помнит ответ агента «кто я» короткий срок (awgbot/bot/agent/who.py), сбрасывает память агент:
пишущий говорит точке модуля прав (awgbot/agent/access/api.py, `changes()`), сборка диспетчера
подписывает на неё память (`who.follow`). Срок «👤 Меню пользователя» администратора второго сервера —
отметка хранилища бота в памяти процесса (awgbot/bot/store/peermenu.py).

Цена ошибки: роль сменилась, а память не сброшена — посторонний с минуту видит меню чужого профиля,
бывший администратор сохраняет доступ; сброс из рабочего потока ждёт цикла бота — запись в базу
встаёт; подписчик уронил запись — действие человека не исполнилось из-за памяти охраны входа.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.access import _changes
from awgbot.agent.access import api as access_api
from awgbot.bot.agent import who
from awgbot.bot.store import Store, peermenu

pytestmark = pytest.mark.unit

UID, OTHER = 5150, 5151
SLOT = -4                     # ключ меньше нуля — производная охраны входа, не аккаунт


@pytest.fixture()
def clock(monkeypatch):
    """Часы памяти: тест двигает их сам (срок — не ожиданием)."""
    t = [1000.0]
    monkeypatch.setattr(who.time, "monotonic", lambda: t[0])
    return t


# ── память ───────────────────────────────────────────────────────────────────

def test_the_term_of_a_record_is_fifteen_seconds(clock):
    cache = who.Cache()
    assert who.TTL_SECONDS == 15.0
    cache.put(UID, "client", "profile", "seen")
    clock[0] += 15.0
    assert cache.get(UID) == ("client", "profile", "seen"), "запись ушла раньше срока"
    clock[0] += 0.001
    assert cache.get(UID) is None, "запись пережила срок"


def test_a_miss_is_none_and_a_new_put_starts_the_term_again(clock):
    cache = who.Cache()
    assert cache.get(UID) is None
    cache.put(UID, "stranger", None)
    clock[0] += 10
    cache.put(UID, "client", "profile")
    clock[0] += 10
    assert cache.get(UID) == ("client", "profile", None)


def test_drop_forgets_one_account_only():
    cache = who.Cache()
    cache.put(UID, "client", None)
    cache.put(OTHER, "client", None)
    cache.drop(UID)
    cache.drop(UID)                                       # забытого нет — ничего
    assert cache.get(UID) is None and cache.get(OTHER) is not None


def test_a_change_without_an_actor_forgets_everything():
    cache = who.Cache()
    cache.put(UID, "client", None)
    cache.put(SLOT, "peer_admin", frozenset({OTHER}))
    cache.changed()
    assert cache.get(UID) is None and cache.get(SLOT) is None


def test_a_change_of_a_telegram_actor_forgets_his_record_only():
    cache = who.Cache()
    cache.put(UID, "client", None)
    cache.put(OTHER, "client", None)
    cache.put(SLOT, "peer_admin", frozenset({OTHER}))
    cache.changed(f"telegram:{UID}")
    assert cache.get(UID) is None
    assert cache.get(OTHER) is not None and cache.get(SLOT) is not None


@pytest.mark.parametrize("actor", ["cli:root", "apikey:7", "system:legacy", "telegram:", "telegram:abc"])
def test_a_change_of_an_actor_the_cache_does_not_key_forgets_everything(actor):
    """Что зависит от терминала или ключа API, память не знает: лишний сброс дешевле устаревшей роли."""
    cache = who.Cache()
    cache.put(UID, "client", None)
    cache.put(SLOT, "peer_admin", frozenset({OTHER}))
    cache.changed(actor)
    assert cache.get(UID) is None and cache.get(SLOT) is None


# ── точка агента ─────────────────────────────────────────────────────────────

def test_the_contract_gives_one_point_of_the_process():
    assert access_api.changes() is access_api.changes() is _changes.POINT


def test_the_point_tells_every_subscriber_the_actor():
    point, told = _changes.Point(), []
    point.subscribe(lambda actor: told.append(("a", actor)))
    point.subscribe(lambda actor: told.append(("b", actor)))
    point.changed()
    point.changed("telegram:5")
    assert told == [("a", None), ("b", None), ("a", "telegram:5"), ("b", "telegram:5")]


def test_a_repeated_subscription_is_one_and_an_unsubscribed_one_is_silent():
    point, cache = _changes.Point(), who.Cache()
    told: list = []
    point.subscribe(told.append)
    point.subscribe(told.append)                          # тот же список — та же функция
    point.subscribe(cache.changed)
    point.subscribe(cache.changed)                        # связанный метод каждый раз новый объект, подписка — одна
    assert len(point._listeners) == 2
    point.changed()
    assert told == [None]
    point.unsubscribe(told.append)
    point.unsubscribe(told.append)                        # не подписан — ничего
    point.changed()
    assert told == [None] and len(point._listeners) == 1


def test_a_failing_subscriber_neither_raises_nor_silences_the_rest(caplog):
    point, told = _changes.Point(), []

    def broken(actor):
        raise RuntimeError("DUMMY")
    point.subscribe(broken)
    point.subscribe(told.append)
    with caplog.at_level(logging.WARNING, logger="awgbot.agent"):
        point.changed()                                   # запись, после которой сказано, не падает
    assert told == [None], "подписчик после отказавшего своего не получил"
    assert any(r.levelno == logging.WARNING for r in caplog.records), "отказ подписчика не попал в журнал"


def test_a_change_told_from_another_thread_resets_the_cache_in_that_thread():
    """Коммит базы и тела резерва говорят точке из рабочих потоков: подписчик исполняется там же,
    цикла бота не ждёт — к возврату из `changed` память уже пуста."""
    point, cache = _changes.Point(), who.Cache()
    point.subscribe(cache.changed)
    cache.put(UID, "admin", None)
    seen_inside: list = []

    def writer():
        point.changed()
        seen_inside.append(cache.get(UID))
    t = threading.Thread(target=writer)
    t.start()
    t.join()
    assert seen_inside == [None]


def test_a_subscription_made_during_a_change_does_not_block_it():
    """Сказавший не держит замка подписки: подписчик, который сам подписывает или снимает, не виснет."""
    point, told = _changes.Point(), []

    def late(actor):
        told.append("late")

    def first(actor):
        told.append("first")
        point.subscribe(late)
        point.unsubscribe(first)
    point.subscribe(first)
    point.changed()
    assert told == ["first"], "перечень обхода изменился на ходу"
    point.changed()
    assert told == ["first", "late"]


# ── привязка бота ────────────────────────────────────────────────────────────

def test_follow_subscribes_the_bot_cache_once():
    point = _changes.Point()
    who.follow(point)
    who.follow(point)                                     # диспетчер собран второй раз в том же процессе
    assert point._listeners == (who.cache.changed,)
    who.cache.put(UID, "client", None)
    try:
        point.changed()
        assert who.cache.get(UID) is None
    finally:
        who.cache.changed()


def test_the_dispatcher_assembly_binds_the_cache_to_the_point_of_the_agent(monkeypatch):
    """Единственная привязка — в сборке охраны входа диспетчера: её и заменит подписка на событие."""
    from awgbot.bot import routers
    bound: list = []
    monkeypatch.setattr(who, "follow", bound.append)

    class Db:
        path = ""

        @staticmethod
        def get_client(pid):
            return None

    class Services:
        db = Db()
    routers.access_for("client", object(), Services())
    assert bound == [access_api.changes()]


def test_without_a_base_file_the_guard_has_no_user_menu_sessions():
    from awgbot.bot import routers

    class Db:
        path = ""

        @staticmethod
        def get_client(pid):
            return None

    class Services:
        db = Db()
    assert routers.access_for("client", object(), Services())._peer_menu is None


# ── срок «👤 Меню пользователя» ──────────────────────────────────────────────

@pytest.fixture()
def menu_clock(monkeypatch):
    t = [5000.0]
    monkeypatch.setattr(peermenu.time, "monotonic", lambda: t[0])
    return t


def test_the_user_menu_session_lasts_half_an_hour_and_then_is_gone(menu_clock):
    menu = peermenu.PeerMenu()
    assert peermenu.TTL_SECONDS == 30 * 60.0
    assert menu.active(UID) is False
    menu.on(UID)
    menu_clock[0] += 30 * 60.0
    assert menu.active(UID) is True, "сессия кончилась раньше получаса"
    menu_clock[0] += 0.001
    assert menu.active(UID) is False, "сессия пережила полчаса"
    assert UID not in menu._until, "истёкшая отметка осталась в памяти"


def test_the_user_menu_session_is_per_account_and_can_be_closed(menu_clock):
    menu = peermenu.PeerMenu()
    menu.on(UID)
    assert menu.active(OTHER) is False
    menu.off(UID)
    menu.off(UID)                                         # не открыта — ничего
    assert menu.active(UID) is False


def test_a_repeated_press_starts_the_half_hour_again(menu_clock):
    menu = peermenu.PeerMenu()
    menu.on(UID)
    menu_clock[0] += 20 * 60
    menu.on(UID)
    menu_clock[0] += 20 * 60
    assert menu.active(UID) is True


def test_the_session_lives_in_the_store_object_and_never_reaches_its_file(tmp_path, menu_clock):
    """Отметка — память объекта хранилища: файл хранилища её не получает, другой объект над тем же
    файлом (бот после перезапуска) её не видит — человек снова на экране роли."""
    path = tmp_path / "ui.db"
    st = Store(str(path))
    st.peer_menu_on(UID)
    assert st.peer_menu_active(UID) is True
    assert not path.exists(), "отметка открыла файл хранилища"
    assert Store(str(path)).peer_menu_active(UID) is False
    st.peer_menu_off(UID)
    assert st.peer_menu_active(UID) is False


def test_the_guard_and_the_handler_reach_one_store_of_a_base(tmp_path):
    """Обработчик «👤 Меню пользователя» ставит отметку в хранилище при базе своих сервисов, охрана
    входа читает её у хранилища при той же базе — объект один на файл в процессе."""
    from awgbot.bot import store

    class Db:
        path = str(tmp_path / "bot.db")

    class Services:
        db = Db()
    store.of(Services()).peer_menu_on(UID)
    try:
        assert store.for_base(Db.path).peer_menu_active(UID) is True
    finally:
        store.of(Services()).peer_menu_off(UID)
