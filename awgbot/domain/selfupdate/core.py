"""core.py — часть пакета selfupdate (см. __init__): цель, установка,
уведомление один раз на версию, итог после рестарта, перезапуск бота —
прежние имена над модулем своей установки агента (`agent/updates/self/`).

Модуль отвечает фактами и кодами; слова для человека — здесь: итог после
перезапуска прежними функциями текста, почему нельзя обновиться, отказ
перезапуска."""
from __future__ import annotations

from awgbot.agent.updates.self._common import DEFAULT_NOTE, AVAILABLE_KEY, MUTE_KEY, NOTIFIED_KEY, REPORTS_KEY
from awgbot.agent.updates.self._common import BlockedError, _DefaultNote, log
from awgbot.common import config
from awgbot.infra import updates
from awgbot.proto import events as ev

__all__ = ["DEFAULT_NOTE", "SelfUpdateCoreMixin", "_DefaultNote", "_notification", "blocked_words", "log", "updates"]


def _su(services):
    """Модуль своей установки сборки агента этого экземпляра — один: прежние методы и
    договор зовут один и тот же объект (память процесса — одна на экземпляр)."""
    return services.agent.updates_self


def blocked_words(b) -> str:
    """Почему обновиться нельзя (`Blocked`) — словами."""
    return ("идёт переезд профилей на поколение "
            f"{b.generation}, а {b.tag} несёт ядро поколения "
            f"{b.release_generation}. Заверши переезд — и обновление станет "
            "доступно: профили на трёх интерфейсах мигрировать нечем.")


class SelfUpdateCoreMixin:
    """Цель, установка, уведомление, итог после рестарта, перезапуск."""

    # ── окна обновления с кнопкой «В меню»: история, а не один id ────────────
    _UPD_REPORTS_KEY = REPORTS_KEY

    def remember_update_report(self, chat_id: int, message_id: int) -> None:
        _su(self).reports_remember(chat_id, message_id)

    def pop_update_reports(self) -> list:
        """[(chat_id, message_id), …] всех запомненных окон; история очищается."""
        return _su(self).reports_take()

    _MUTE_KEY = MUTE_KEY
    _NOTIFIED_KEY = NOTIFIED_KEY

    def updates_muted(self) -> bool:
        return _su(self).muted()

    def mute_updates(self) -> None:
        """Выключить автоуведомления и стартовую проверку об обновлениях.
        Ручная проверка «Обновление бота» продолжает работать."""
        _su(self).mute_on()

    def normalize_update_schedule(self) -> bool:
        """3.2.0: расписания «никогда» больше нет ни у одной роли — проверка
        идёт всегда ради строки «⬆️ Доступна vX». Прежнее never (старый conf,
        правка руками) → «месяц» и выключенные уведомления. Одно место на старт
        обеих ролей и на открытие раздела; планировщик never не знает вовсе.
        Возвращает, была ли перезапись."""
        return _su(self).normalize_schedule()

    def unmute_updates(self) -> None:
        """Включить автоуведомления об обновлениях обратно."""
        _su(self).mute_off()

    def _generation_ceiling(self):
        """Потолок поколения для цели обновления: идёт переезд — не дальше его
        цели; иначе потолка нет. Роль без переезда — потолка нет."""
        return _su(self).generation_ceiling()

    def adopt_installed_digest(self) -> bool:
        """Старт: digest выпуска, сверенный установщиком, `awg-bot update` или
        апдейтером самообновления (файл installed-digest в каталоге данных), —
        в базу, файл прочь (marks.py)."""
        return _su(self).adopt_installed_digest()

    def clear_update_pending(self) -> None:
        """Обновление не взлетело до апдейтера — снять флаг, иначе следующий
        старт принесёт ложное «не применилось»."""
        _su(self).clear_pending()

    def update_next(self):
        """Цель обновления (updates.Release) или None: последний релиз для роли
        с учётом обязательных ступеней, потолка поколения при идущем переезде,
        метаданных релизов. Сетевые ошибки гасим в None; признак сбоя — в
        потоке вызова (update_check), а не общим атрибутом."""
        return _su(self).next()

    def update_check(self):
        """(цель, сбой сети) — update_next с признаком сбоя этого вызова."""
        return _su(self).check_pair()

    _AVAILABLE_KEY = AVAILABLE_KEY

    def update_scan_checked(self):
        """(цель, сбой сети) — update_scan с признаком сбоя этого вызова."""
        return _su(self).scan_checked()

    def update_scan(self):
        """Периодическая проверка: запомнить цель обновления (тег или пусто)
        независимо от того, включены ли уведомления. Возвращает Release или
        None; сетевой сбой прежний тег не стирает (признак — update_scan_failed)."""
        return _su(self).scan()

    update_scan_failed = False

    def update_available_tag(self) -> str:
        """Тег последней найденной версии (для строки «⬆️ Доступна vX»); пусто —
        обновляться не на что, ещё не проверяли или тег не новее установленной."""
        return _su(self).available_tag()

    def update_to_notify(self, scanned=...):
        """Для планировщика/старта: Release, о котором НАДО уведомить, с отметкой
        «уведомлён» (до отправки); None — не о чем."""
        return _su(self).to_notify(scanned)

    def update_block_reason(self, release=None) -> str:
        """Почему обновляться нельзя прямо сейчас, или пустая строка: переезд
        ИДЁТ, а поставка привезла поколение AmneziaWG дальше его цели. Без
        аргумента — про экран «Обновления»."""
        got = _su(self).blocked(release)
        return "" if got is None else blocked_words(got)

    def apply_update(self, release, *, hold="") -> None:
        """Скачать ассет следующей версии, сверить sha256 и запустить апдейтер
        (он остановит и заменит сервис). UpdateError пробрасывается — обработчик
        покажет пользователю причину, сервис остаётся жив. Перед запуском —
        update_pending=tag; hold — шаг набора (id хода или команды). Поколение
        модуль отказывает кодом — здесь его слова (код остаётся при отказе)."""
        try:
            _su(self).apply_update(release, hold=hold)
        except BlockedError as e:
            raise BlockedError(e.blocked, blocked_words(e.blocked)) from None

    def confirm_applied_update(self):
        """Стартовая сверка результата self-update: было обновление
        (update_pending) — Notification с итогом (флаг стёрт), иначе None.
        Успех: «успешно обновлен до X» + changelog установленной версии под
        катом + кнопка «В меню»; шаг набора — своим текстом роли."""
        got = _su(self).confirm()
        if got is None:
            return None
        if got.note is not DEFAULT_NOTE:
            return got.note
        from awgbot.domain.notices.updates import update_applied, update_not_applied
        # кнопка «В меню» — по имени клавиатуры: собирает её слой бота
        if got.ok:
            return _notification(config.ADMIN_ID, update_applied(got.pending, got.changes),
                                 keyboard="update_done", kind=ev.evt_softwareUpdate_applied)
        return _notification(config.ADMIN_ID, update_not_applied(
            got.pending, config.INSTALLED_VERSION), keyboard="update_done", kind=ev.evt_softwareUpdate_not_applied)

    # ── перезапуск бота: обещание «вернётся через несколько секунд» и его
    # исполнение новым процессом — одинаково у обеих ролей ──────────────

    def set_restart_wait(self, chat_id: int, message_id: int) -> None:
        """Запомнить сообщение «бот перезапускается»: новый процесс подменит его
        панелью."""
        _su(self).restart_wait_set(chat_id, message_id)

    def pop_restart_wait(self):
        """(chat_id, message_id) обещания или None. Одноразово."""
        return _su(self).restart_wait_take()

    def peek_restart_wait(self) -> bool:
        """Обещание «бот перезапускается» стоит (перезапуск уже в пути) — без снятия."""
        return _su(self).restart_wait_peek()

    def restart_bot(self) -> None:
        """Перезапустить сам сервис бота. Приказ ставит в очередь служба хоста
        (без ожидания итога): ответ приходит раньше, чем сервис остановят, а
        `systemctl restart` из своего процесса убил бы нас на середине команды.
        Служба хоста отказала — отказ словами для человека: сервис работает,
        как работал."""
        try:
            _su(self).restart_service()
        except updates.UpdateError as e:
            from awgbot.domain.services import ServiceError
            raise ServiceError(str(e)) from None


def _notification(*args, kind: str = "", variant: str = "", **kwargs):
    """Ленивый импорт: Notification живёт в services, а services подмешивает
    этот модуль — прямой импорт замкнул бы цикл на уровне модулей. kind и
    variant — событие из каталога: его знает вызывающий."""
    from awgbot.domain.services import Notification
    return Notification(*args, kind=kind, variant=variant, **kwargs)
