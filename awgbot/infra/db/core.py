"""core.py — прежние имена доступа поверх ядра агента (соединение на поток и
транзакции — в agent/kernel/db.py), состояние «ключ → строка» (сам SQL — у шва
agent/kernel/state.py) и состояние
переезда, от которого зависит видимость устройств.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from awgbot.agent.access import api as _access
from awgbot.agent.kernel import db as _kernel
from awgbot.agent.kernel import state as _state
from awgbot.common import config

# Состояние переезда профилей. Константы живут ЗДЕСЬ, а domain/migration/ их
# импортирует: фильтру видимости устройств состояние нужно прямо в запросе, а
# infra не может тянуть domain. Дублирование строк уже успело разъехаться
# однажды — потому и константы.
MIGRATION_STATE_KEY = "migration_state"
MIGRATION_RUNNING = "running"


# ─────────────────────────────────────────────────────────────────────────────
# Подключение
# ─────────────────────────────────────────────────────────────────────────────

class DatabaseCore:
    """Соединение и транзакции — основание, на котором стоят миксины Database.
    Сами они — у ядра агента; здесь прежние имена и то, чего ядру знать нельзя:
    триггеры журнала на соединение и то, что сбрасывает коммит (горячие ключи; память
    «кто это» у клиента — через точку модуля прав)."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._kernel = _kernel.Kernel(self.path, on_connect=(self._jrn_install,))
        # Участники, привязки, роли и коды — таблицы модуля идентичности агента: прежний слой
        # пишет в них его же хранилищем, а не своим SQL (один писатель формы строк).
        from awgbot.agent.identity.store import Store as _IdentityStore
        self._ident = _IdentityStore(self._kernel)
        # подписчики коммита — в прежнем порядке действий: горячие ключи, память «кто это», крючок пакета
        self._kernel.on_commit(lambda _kind: self._hot_state_drop())
        self._kernel.on_commit(lambda _kind: _access.changes().changed())   # любая запись → охрана входа спросит заново
        self._kernel.on_commit(self._commit_relay)
        # следы интерфейса — в хранилище бота рядом с базой: их коммит для этих подписчиков — коммит базы
        from awgbot.infra.db.nav import bind as _bind_ui
        _bind_ui(self)
        # Инициализируем соединение основного потока (для init_schema).
        self._connection()

    def _ui_committed(self, kind: str) -> None:
        """Коммит хранилища бота при этой базе: те же подписчики и в том же порядке, что у коммита базы."""
        for fn in (lambda: self._hot_state_drop(), _access.changes().changed, lambda: self._commit_relay(kind)):
            try:
                fn()
            except Exception:                           # noqa: BLE001 — подписчик не роняет запись (как у ядра)
                pass

    def _connection(self) -> sqlite3.Connection:
        """Соединение, привязанное к текущему потоку; внутри транзакции — её
        соединение (подробности — Kernel.conn)."""
        return self._kernel.conn()

    @property
    def _txl(self) -> threading.local:
        """Транзакция потока (глубина, её соединение) — у ядра."""
        return self._kernel._txl

    def _jrn_install(self, conn: sqlite3.Connection) -> bool:
        """Запрет записи решений не держателю эпохи — временными триггерами на
        соединение (util/rsvjrn): мимо них из процесса не пишет никто. До
        init_schema таблиц нет (ответ «рано») — init_schema зовёт снова."""
        from awgbot.util.rsvjrn import triggers
        try:
            return bool(triggers.install(conn, guest=bool(getattr(config, "GUEST", False))))
        except sqlite3.Error as e:                          # повреждённая схема — пусть падает запрос, а не соединение
            import logging
            logging.getLogger("awgbot.db").error("журнал: триггеры запрета не поставлены: %s", e)
            return True                                     # не повторять на каждом запросе

    def _jrn_triggers(self, conn: sqlite3.Connection | None = None) -> None:
        """Схема на месте: триггеры — на это соединение, а соединения других
        потоков, открытые раньше, доустановят при следующем запросе."""
        self._kernel.rehook(conn)

    def close(self) -> None:
        """Закрыть соединение этого потока и отпустить соединения остальных
        (подменой хранилища — Kernel.close); своё соединение посреди
        транзакции закрывается на выходе из неё."""
        self._kernel.close()

    # ── вид транзакции и крючок коммита (пакет переезда резерву) ─────────────
    # Писатели счётчиков помечают транзакцию «counters», всё прочее — «data»
    # (зачем — у ядра, рядом с константами); крючок коммита получает вид
    # внешней транзакции.
    _TX_COUNTERS = _kernel.COUNTERS
    _TX_DATA = _kernel.DATA

    def _tx_note(self, kind: str) -> None:
        """Писатели счётчиков зовут ПОСЛЕ своих записей (Kernel.note)."""
        self._kernel.note(kind)

    def set_commit_hook(self, fn) -> None:
        """fn(kind) — после каждого коммита внешней транзакции; None — снять."""
        self.__dict__["_commit_hook"] = fn

    def _commit_relay(self, kind: str) -> None:
        hook = self.__dict__.get("_commit_hook")
        if hook is not None:
            hook(kind)                                  # исключение крючка гасит ядро: крючок не роняет запись

    @contextmanager
    def _tx(self, immediate: bool = False) -> Iterator[sqlite3.Cursor]:
        """Транзакция с поддержкой вложенности: commit/rollback делает только
        внешний уровень (Kernel.tx). immediate — см. transaction()."""
        with self._kernel.tx(immediate=immediate) as cur:
            yield cur

    @contextmanager
    def transaction(self, immediate: bool = False) -> Iterator[None]:
        """Групповая транзакция: всё внутри — атомарно, один commit.
        Используется опросчиком трафика (целостность дельт + меньше fsync).

        immediate — замок записи с первой строки (BEGIN IMMEDIATE), а не с
        первой записи: для «прочитал — решил — записал», где решение по
        прочитанному до замка затёрло бы параллельную правку (сроки против
        продления, лимиты против месячного сброса, паузы, перепривязка). Не по
        умолчанию: длинная транзакция опросчика держала бы замок все свои
        чтения. Внутри уже идущей транзакции — без эффекта (её вид решил
        внешний уровень)."""
        with self._tx(immediate):
            yield


    # ── состояние: ключ → строка ──────────────────────────────────────────────

    # Состояние переезда читает каждый list_devices/count_devices (видимость пар):
    # держим в памяти, инвалидация — на каждом коммите (_tx и сырые коммиты
    # применителя журнала): горячий ключ пишет не только set_state, но и
    # применение событий держателя, и перенос хвоста. Ключи-«горячие» — явно.
    _HOT_STATE_KEYS = (MIGRATION_STATE_KEY,)

    def _hot_state_drop(self) -> None:
        """Забыть горячие ключи после коммита. Поколение — против гонки: поток,
        прочитавший базу ДО коммита, не кладёт в кэш прочитанное после сброса."""
        self.__dict__["_hot_gen"] = self.__dict__.get("_hot_gen", 0) + 1
        self._hot_state.clear()

    @property
    def _hot_state(self) -> dict:
        d = self.__dict__.get("_hot_state_map")
        if d is None:
            d = self.__dict__["_hot_state_map"] = {}
        return d

    def get_state(self, key: str) -> Optional[str]:
        if key in self._HOT_STATE_KEYS and key in self._hot_state:
            return self._hot_state[key]
        gen = self.__dict__.get("_hot_gen", 0)
        value = _state.get(self._connection(), key)
        if key in self._HOT_STATE_KEYS and gen == self.__dict__.get("_hot_gen", 0):
            self._hot_state[key] = value
        return value

    def state_former(self) -> bool:
        """База ещё прежней раскладки: состояние лежит одной общей таблицей, шаги
        схемы впереди (их исполняет только старт службы). Шов такую таблицу не
        читает — инструмент терминала, попавший в окно между подменой кода и
        первым стартом, спрашивает об этом сам."""
        names = (str(r[0]) for r in self._connection().execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"))
        return _state.former(names)

    def get_state_former(self, key: str) -> Optional[str]:
        """Значение ключа из прежней общей таблицы — только чтение (см. state_former)."""
        return _state.former_get(self._connection(), key)

    def get_state_json(self, key: str, default):
        """Ключ state как JSON того же типа, что default (dict или list);
        пусто, мусор или другой тип — default. Дефолт не разделяется между
        вызовами: возвращается копия."""
        import json
        try:
            data = json.loads(self.get_state(key) or "null")
        except json.JSONDecodeError:
            data = None
        if isinstance(data, type(default)) and not isinstance(data, bool):
            return data
        return type(default)(default)

    @property
    def commits(self) -> int:
        """Сколько транзакций закоммичено этим экземпляром (для тестов и
        самопроверки: тик без изменений обязан стоить ноль коммитов)."""
        return self._kernel.commits

    def set_state(self, key: str, value: str) -> bool:
        """Записать ключ состояния; то же значение — НЕ пишется и не
        коммитится. Стрики, флаги и метки живости пишутся каждый тик, и до
        этого каждый вызов был транзакцией с fsync — ~10 000 записей в сутки на
        хост впустую, на шлюзе это ресурс SD-карты. Возвращает, была ли запись."""
        was = _state.get(self._connection(), key)
        if was is not None and was == value:
            if key in self._HOT_STATE_KEYS:
                self._hot_state[key] = value
            return False
        with self._tx() as cur:
            # состояние — данные пользователей только для ключей белого списка пакета
            # (почта выхода из паузы и подобное); стрики, отметки и ключи резерва — счётчики
            from awgbot.util.rsvpkg.bot import GUEST_STATE
            _state.put(cur, key, value)
            self._tx_note(self._TX_DATA if key in GUEST_STATE else self._TX_COUNTERS)   # отметка — ПОСЛЕ записи
        if key in self._HOT_STATE_KEYS:
            # ПОСЛЕ записи: сброс до неё давал другому потоку положить в кэш
            # старое значение, и двойники не рождались до следующей записи
            self._hot_state[key] = value
        return True

    def migration_visibility_running(self) -> bool:
        """Каким комплектом пары жить экранам и выдаче — новым или старым.

        Условие ОБЯЗАНО совпадать с services.migration_running: и состояние, и
        оба конфиг-ключа. Пока фильтр читал сырое состояние, очистка ключей в
        app.yaml (аварийный рубильник) выключала механику, но НЕ видимость —
        людям продолжали показываться двойники, чьи конфиги больше не выдаются.
        """
        return bool(config.MIGRATION_INTERFACE and config.MIGRATION_SUBNET_PREFIX
                    and (self.get_state(MIGRATION_STATE_KEY) or "") == MIGRATION_RUNNING)

    # Висячий twin_of (старую строку пары удалила сверка) читается как «пары
    # нет»: иначе после завершения переезда двойник с битой ссылкой пропадал бы
    # из ВСЕХ списков навсегда — пир работает, человек подключён, а устройства
    # нет ни у него, ни у админа. Условие — у хранилища модуля устройств
    # (видимость при `running=False`).
