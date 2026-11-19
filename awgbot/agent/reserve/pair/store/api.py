"""api.py — внутренний договор строки пары и месячного итога трафика через второй сервер (`pair/store`):
`PairStore`.

Хранилище владеет таблицами `reserve_peer` (строка пары, одна на сервер) и `reserve_traffic_monthly` (итог трафика
через второй сервер по закрытым месяцам и направлениям). Обе — класс «местное»: журналом не едут, в реплику пакета
не идут (`reserve_traffic_monthly` — идёт: итоги — данные администратора), в резервную копию идут. Записи строки
пары — в транзакции вызывающего (курсор `cur`): строка пары меняется вместе со строкой автомата `pair` и ролью
администратора второго сервера одной фиксацией (сопряжение, удаление). Чтения без `cur` — чтением ядра, ничего не
пишут.

Не занимается: приглашением (поле `invite` строки автомата `pair`, форма — `model.Invitation`; пишет его только
переход автомата), ролью администратора второго сервера (`identity.peer_admin_put` — автомат `peer_admin`), ключами
линка (конфиг линка у службы хоста — `pair/_host`) и ключами переезда (`pair/keys`), счётчиками трафика клона
(`traffic`; итог месяца кладёт `move/traffic`). Удаление пары (`peer_drop`) итогов трафика не трогает — как в 4.2.0.

Зовут: автомат `pair` (сопряжение — `peer_new`, слово `st` — `peer_put`, удаление — `peer_drop`), автомат
`peer_admin` (есть ли пара — снимок фактов), сессия (роль в линке, адреса /30, порт канала), `rfpeer` (порт
`rfpeer.api.Pair`: имя, линк, адреса — `peer_name`, `link`, `peer4`, `self4`), `record` (адрес пары —
`peer_ip`), `move/traffic` (итог месяца — `month_put`), чтения экранов (`peer`, `months`), `reserve/serves.py`
(`backups.Pair.link`), сторож обновления без агента `tools/rsvbusy` (есть ли пара — только чтением).

Сборка (`build.py` подпакета): `build(kernel)` — `kernel: kernel.db.Kernel` (соединение и транзакции; моменты
записи пишет SQL с поясом хоста). Операторы создания обеих таблиц — `pair/store/schema.py` (`TABLES`, форма
`kernel.schema.Table`; их собирает схема модуля резерва). Шагов старта и тактов нет.
"""
from __future__ import annotations

import sqlite3
from typing import Protocol

from awgbot.agent.reserve.model import PeerName
from awgbot.agent.reserve.pair.store.model import Addrs, Dir, Month, MonthRow, Peer, PeerPut, Role
from awgbot.proto.types import Addr4, Bytes, IfName, Net4, Port


class PairStore(Protocol):
    # ── строка пары ──────────────────────────────────────────────────────────
    def peer(self, cur: sqlite3.Cursor | None = None) -> Peer | None:
        """Строка пары; `cur` — транзакция вызывающего (снимок фактов автомата). Пары нет — `None`. Таблицы нет —
        `None` по сверке `sqlite_master`, не по тексту ошибки базы. Ничего не пишет."""

    def peer_new(self, cur: sqlite3.Cursor, *, name: PeerName, host: str, link: IfName, cidr: Net4, pair_port: Port,
                 peer_port: Port, role: Role, bot: str) -> Peer:
        """Сопряжение состоялось (`pair` по `accept_commit` у принявшего, `pair_admin` у пригласившего): прежняя
        строка — прочь, новая — той же транзакцией, что строка автомата и роль администратора второго сервера.
        Момент создания — момент записи."""

    def peer_put(self, cur: sqlite3.Cursor, put: PeerPut) -> bool:
        """Правка полей строки пары по слову второй стороны (только названные поля). Пары нет — ничего, `False`
        (позднее `st` после удаления пары строку не заводит); значения те же — `False`."""

    def peer_drop(self, cur: sqlite3.Cursor) -> bool:
        """Удаление пары: строка — прочь в транзакции перехода (`pair` по `button:unpair`, `tick:pair_confirm`,
        `word:peer_gone`). Итоги трафика остаются. Строки не было — `False`."""

    # ── удобные чтения строки (без транзакции) ───────────────────────────────
    def paired(self) -> bool:
        """Пара есть (строка есть). Таблицы нет — `False`."""

    def peer_name(self) -> PeerName:
        """Имя второго сервера; пары нет — пусто."""

    def link(self) -> IfName | None:
        """Интерфейс линка пары; пары нет — `None`."""

    def addrs(self) -> Addrs | None:
        """Свой адрес и адрес второй стороны в /30 линка пары (по роли: принявший — первый хост, пригласивший —
        второй). Пары нет или /30 не разобран — `None`."""

    def peer4(self) -> Addr4 | None:
        """Адрес второй стороны в линке пары (`addrs().peer4`); нет — `None`."""

    def self4(self) -> Addr4 | None:
        """Свой адрес в линке пары (`addrs().self4`); нет — `None`."""

    # ── итог трафика через второй сервер по месяцам ──────────────────────────
    def month_put(self, cur: sqlite3.Cursor | None, month: Month, dir: Dir, rx: Bytes, tx: Bytes) -> None:
        """Закрыть месяц: одна строка на месяц и направление, повтор — замена (в транзакции вызывающего; без `cur`
        — своей)."""

    def months(self, limit: int = 12) -> tuple[MonthRow, ...]:
        """Итоги по месяцам — новые первыми, внутри месяца по имени направления (`in` раньше `out`); не больше
        `limit`."""

    def month(self, month: Month, dir: Dir) -> MonthRow | None:
        """Итог одного месяца и направления; нет — `None`."""


__all__ = ["PairStore"]
