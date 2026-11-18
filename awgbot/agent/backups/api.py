"""api.py — договор модуля backups: резервная копия сервера AWG и восстановление из неё.

Ведёт копии администратор: задаёт ключевую фразу, снимает копию кнопкой, присылает копию и
запускает восстановление. Интерфейса может не быть (сервер без настроенного Telegram): копия по
расписанию и по изменению снимается и ложится в каталог; при канале «чат» её событие ждёт
подписчика по своему сроку, повтора «собрана, но не доставлена» нет, пока адаптер выключен —
это не сбой доставки. Такты своего процесса (`jobs.py`) снимают копию по расписанию и после
изменения, которое делает прежнюю копию негодной (сверка отпечатков, будится коммитом `slots`,
`reserve`, `peers`), ждут шлюзы после восстановления; шаг старта докладывает итог
восстановления событием. Резерв сливает реплику при возврате пользователей. Слова уведомлений
строит тот, кто показывает. Ключевой фразы и ключа копий нет ни в одном ответе и ни в одном
отказе.

Восстановление выпуск сервера не меняет: копию, снятую на выпуске не новее установленного,
восстанавливает установленный код; копия с выпуска новее — отказ `newer` (сначала обновиться).

Отказы — `failed{why}` кодами `model.py`; пара мешает — `away`, `reserve_hosting`, `reserve_busy`
(`data.peer`), `reserve_waiting` (`data.wait`, `data.peer`) — до расшифровки. Гостевому экземпляру
открыто только `state` (`SERVED`).
"""
from __future__ import annotations

from typing import Annotated, Final, Protocol

from awgbot.agent.access.model import ADAPTERS, ADMINS, CHAT, internal, rule
from awgbot.agent.backups.model import (BackupsState, CopyName, DbPath, Episode, FileName, Fingerprint, Held,
                                        Inspection, Made, MergeReport, Phrase, RestoreReady)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd, IfName, Max, Moment


class Hold(Protocol):
    """Порт: мешает ли пара серверов действию над хостом (тот же протокол из одного метода, что у
    `updates`, со своим типом `Held`). Исполняет `reserve` над `away_guard()`; роли без пары —
    `backups/serves.py::NoHold`."""

    def held(self) -> Held | None:
        """`None` — можно. Иначе — что мешает (`away`, `reserve_hosting`, `reserve_busy`,
        `reserve_waiting`)."""


class Pair(Protocol):
    """Порт: что копии нужно от пары серверов. Исполняет `reserve`; ролей без пары —
    `backups/serves.py::NoPair`. Почему порт, а не `wake`: «идёт приглашение» и имя линка нужны
    в момент снятия копии."""

    def link(self) -> IfName | None:
        """Интерфейс линка пары — его конфиг идёт в копию; пары нет — `None`."""

    def invite_live(self) -> bool:
        """Идёт приглашение пары: ключ стороны принявшего ещё в базе — копия ждёт."""

    def print(self) -> Annotated[str, Max(64)]:
        """Отпечаток того, что пара кладёт в копию (ключи линка пары): изменился — нужна свежая
        копия. Пары нет — пусто."""


class Api(Protocol):
    # ── раздел копий ─────────────────────────────────────────────────────────
    @read
    @rule(ADMINS)
    def state(self) -> BackupsState:
        """Задана ли фраза, куда уходит копия, строки слотов, ждёт ли копия конца подключения или
        смены ключей и нужна ли свежая копия по изменению. Мгновенная."""

    @read
    @rule(ADMINS)
    def open(self, name: CopyName) -> Fd:
        """Файл копии из каталога копий — по имени из `Made`, на чтение. Нет такого файла или
        имя не копии — `failed{why: no_file}`. Мгновенная."""

    # ── действия администратора ──────────────────────────────────────────────
    @act
    @rule(ADMINS, via=CHAT)
    def phrase_set(self, phrase: Phrase) -> None:
        """Задать или сменить ключевую фразу копий (пробелы по краям не в счёт). Фраза в ответах
        не возвращается никогда. Короче `PHRASE_MIN` — `failed{why: short}`. Мгновенная."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def make(self) -> Made:
        """Снять копию сейчас: один шифрованный файл в каталоге копий (в нём остаются последние
        пять, последняя полная — всегда). При канале «почта» письмо шлёт само действие — ответ
        несёт `mailed_to`; письмо не ушло — `mail_failed`, копия ждёт доставки в чат. Снимок
        базы не снялся — копия частичная. Следы интерфейса бот отдаёт файлом `state/ui.json`
        (`channels.telegram.ui_export("all")`); бота нет или не ответил — копия без этого файла
        (не отказ и не частичная). Фраза не задана — `failed{why: no_phrase}`; служба хоста не
        отдала файлы — `failed{why: host, op, code, why, detail, path}`, копии нет: конфиг, который
        не прочитан (`why: read`, `path` — какой), копию отменяет, а не выпадает из неё молча.
        Ходит к службе хоста и в сеть (почта)."""

    @act
    @rule(ADMINS | ADAPTERS, via=CHAT)
    def delivered(self, made_at: Moment, refused: bool = False) -> None:
        """Копия, снятая в `made_at` (кнопкой или тактом), доставлена в чат администратора —
        или чат отверг её насовсем (`refused`: повтор того же файла впустую). Отметка «нужна
        копия», поставленная не позже снятия, закрыта; месячная копия — её месяц закрыт. Что это
        была за копия, модуль знает по моменту сам. У копий такта то же исполняет действие «после
        доставки» их события (`backups.delivered`, `backups.refused`). Мгновенная."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def inspect(self, blob: Fd, filename: FileName = "") -> Inspection:
        """Присланный файл: расшифровать своей фразой, проверить метку и план, отложить под
        отпечатком на час (прежний отложенный — прочь). Ответ — план для вопроса (с выпуском, на
        котором снята копия). Отказы `failed{why}`: `open`, `not_backup`, `no_phrase`,
        `wrong_phrase`, `too_old` (снята ниже своей линии — у 5.0.0 копии 4.x не принимаются),
        `newer` (снята на выпуске новее установленного: `data.version`, `data.installed`),
        `copy_generation`, `other_admin`, `build_copy`, `schema_newer`, `db_unreadable` (у правила
        приёма — `data.version`); пара мешает — до расшифровки. Сети не ходит."""

    @read
    @rule(ADMINS)
    def restore_ready(self, fp: Fingerprint) -> RestoreReady:
        """Что кнопке восстановления знать до ответа на нажатие: идёт ли восстановление,
        отложена ли копия под отпечатком и не занят ли установщик. Ничего не готовит и не
        скачивает. Ходит к службе хоста (занятость установщика)."""

    @act(time="script")
    @rule(ADMINS, via=CHAT)
    def restore(self, fp: Fingerprint) -> None:
        """Восстановить отложенную копию установленным кодом: копия и план — на месте
        восстановления; запуск вне процесса агента (`update.restore` службы хоста: остановит
        службы, сольёт копию с текущим, запустит службы; итог скажет событие после старта).
        Отложенная копия убирается. Отказы: `no_file`, `running`, `installing`; пары — отложенная
        копия остаётся, повторить можно; запуск не принят — `failed{why: launch, op, code, why,
        detail}`: подготовленное (копия на месте восстановления, план) и отложенная копия убраны
        этим же вызовом — файл с ключами на диске не задерживается. Осиротевшее подготовленное
        убирает такт `backups.sweep`."""

    @act
    @rule(ADMINS, via=CHAT)
    def restore_drop(self, fp: Fingerprint) -> None:
        """Отказаться от отложенной копии: файл с ключами на диске не задерживается. Нет такой —
        ничего не делает. Мгновенная."""

    # ── резерву ──────────────────────────────────────────────────────────────
    @act(time="script")
    @internal
    def merge_return(self, cur: DbPath, base: DbPath, rep: DbPath, no_delete: bool,
                     episode: Episode | None = None) -> MergeReport:
        """Возврат пользователей с резерва: реплика `rep` сливается в живую базу `cur` на месте
        против снимка `base`; решения в это время никто не пишет (служба остановлена или
        вызывающий придержал такты решений). `no_delete` — `base` не настоящий снимок: удалённое
        на резерве не выводится; `episode` — номер эпизода: той же транзакцией модуль пишет свою
        отметку «эпизод слит» (`st_backups.merge_episode`). Правила данных после слияния —
        операциями владельцев (`blocks.merge`, `traffic.recheck`, `subscription.recheck`). Отказы с
        откатом: `failed{why: unruled | orphans}`."""

    @read
    @internal
    def merged(self) -> Episode | None:
        """Последний слитый эпизод возврата; `None` — отметки нет."""

    @act
    @internal
    def merged_forget(self) -> None:
        """Возврат закончен: отметку слитого эпизода — прочь."""


_ALL: Final = frozenset({"state", "open", "restore_ready", "phrase_set", "make", "delivered", "inspect", "restore",
                         "restore_drop", "merge_return", "merged", "merged_forget"})
SERVED: Final = {"server": _ALL, "gateway": frozenset(), "guest": frozenset({"state"})}
