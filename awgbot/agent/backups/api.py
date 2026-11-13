"""api.py — договор модуля backups: резервная копия сервера AWG и восстановление из неё.

Ведёт копии администратор: задаёт ключевую фразу, снимает копию кнопкой,
присылает копию и запускает восстановление. Такты своего процесса снимают копию
по расписанию и после событий, ждут шлюзы после восстановления; соседние модули
отмечают события, после которых нужна свежая копия, резерв сливает реплику при
возврате пользователей. Слова уведомлений строит тот, кто показывает: модуль
отвечает фактами. Ключевой фразы и ключа копий нет ни в одном ответе и ни в
одном отказе.
"""
from __future__ import annotations

from typing import Annotated, Protocol

from awgbot.agent.backups.model import (BackupsState, CopyFact, CopyName, DbPath, EventKind, FileName,
                                        Fingerprint, Inspection, Made, MarkAt, MergeMark, MergeReport, Month,
                                        Phrase, Prepared, RestoreDone, RestoreMerge, RestoreReady, WaitFact)
from awgbot.agent.slots.model import SlotId
from awgbot.proto.ops import act, read
from awgbot.proto.types import Fd, Max, Moment

MailTo = Annotated[str, Max(254)]                        # ящик, куда ушла копия; пусто — ящик отключили следом


class Api(Protocol):
    # ── раздел копий ──────────────────────────────────────────────────────────
    @read
    def state(self) -> BackupsState:
        """Задана ли фраза, куда уходит копия, строки слотов, ждёт ли копия
        конца подключения или смены ключей и нужна ли свежая копия по событию."""

    @read
    def open(self, name: CopyName) -> Fd:
        """Файл копии из каталога копий — по имени из `Made`, на чтение. Нет
        такого файла или имя не копии — `failed{why: no_file}`."""

    # ── действия администратора ───────────────────────────────────────────────
    @act
    def phrase_set(self, phrase: Phrase) -> None:
        """Задать или сменить ключевую фразу копий (пробелы по краям не в счёт).
        Фраза в ответах не возвращается никогда. Короче `PHRASE_MIN` —
        `failed{why: short}`; на гостевом экземпляре — `failed{why: guest}`."""

    @act(time="script")
    def make(self) -> Made:
        """Снять копию сейчас: один шифрованный файл в каталоге копий (в нём
        остаются последние пять, последняя полная — всегда). Снимок базы не
        снялся — копия частичная, без базы. Фраза не задана —
        `failed{why: no_phrase}`; на гостевом экземпляре — `failed{why: guest}`."""

    @act(time="script")
    def inspect(self, blob: Fd, filename: FileName = "") -> Inspection:
        """Присланный файл: расшифровать своей фразой, проверить метку и план,
        отложить под отпечатком на час (прежний отложенный — прочь). Ответ —
        план для вопроса и переход на выпуск копии фактом. Отказы
        `failed{why}`: `open`, `not_backup`, `random_key`, `no_phrase`,
        `wrong_phrase`, `gw_copy`, `too_old`, `copy_generation`, `other_admin`,
        `build_copy`, `schema_newer`, `schema_older`, `db_unreadable`
        (у правила приёма — `data.version`; у `too_old` ещё `data.floor`,
        когда отказано не по линии совместимости, а по нижней границе копий
        4.x); база копии 4.x не прошла шаг схемы — `step_failed`
        (`data.cause` — код причины ядра, `data.detail` — она же словами ядра,
        у ключей состояния без владельца — `data.keys`); выпуск копии не годится — `not_release`, `github_down`,
        `no_release`, `other_digest`, `meta_bad`, `other_generation`,
        `up_requires` (`data.version`, у поколения — `data.generation` и
        `data.here`, у минимума — `data.requires`); пара занята
        пользователями — до расшифровки: мои у второго сервера или его — у
        меня — `failed{why: reserve_away | reserve_hosting}` (`data.peer`),
        ждём правки журнала — `failed{why: reserve_waiting}` (`data.wait`:
        `tail` | `journal`, `data.peer`); на гостевом экземпляре —
        `failed{why: guest}`."""

    @act(time="script")
    def mail(self, made_at: Moment, names: list[CopyName]) -> MailTo:
        """Снятую копию (`make`: момент и файлы) — письмом на подключённый ящик,
        теми же словами, что у копии такта. Ушло — ответ: ящик; отметка события,
        поставленная не позже снятия копии, закрыта, как доставкой. Имя не копии
        или файла нет в каталоге копий — `failed{why: no_file}`; письмо не ушло —
        `failed{why: mail}` (`data.detail` — отказ почты словами), отметка
        события остаётся; на гостевом экземпляре — `failed{why: guest}`."""

    @act
    def make_delivered(self, made_at: Moment) -> None:
        """Копия кнопкой (`make`, снята в `made_at`) доставлена в чат
        администратора: отметка события, поставленная не позже снятия, закрыта —
        второй копии по ней не будет. Месячную копию не трогает (её закрывает
        `copy_delivered` своего процесса). На гостевом экземпляре —
        `failed{why: guest}`."""

    @read
    def restore_ready(self, fp: Fingerprint) -> RestoreReady:
        """Что кнопке восстановления знать до ответа на нажатие: идёт ли
        восстановление, отложена ли копия под отпечатком и не занят ли замок
        установки. Ничего не готовит и не скачивает: подготовка с выпуском копии
        бывает долгой, а «файла уже нет» и «уже восстанавливаю» человек слышит
        всплывашкой на само нажатие."""

    @act(time="script")
    def restore_prepare(self, fp: Fingerprint) -> Prepared:
        """Подготовить восстановление отложенной копии: выпуск копии скачан, если
        нужен переход, копия и план — на месте восстановления. Нет отложенной
        или её срок вышел — `failed{why: no_file}`; уже запущено —
        `failed{why: running}`; идёт обновление, фиксация или откат —
        `failed{why: install_busy}`; выпуск не скачать — `failed{why}` перехода
        (`github_down`, `no_release`, `other_digest`, `meta_bad`,
        `other_generation`, `up_requires`, `not_release`, `fetch_failed`):
        отложенная копия остаётся, подготовку можно повторить; пара занята
        пользователями — до выпуска копии те же отказы, что у `inspect`
        (`reserve_away`, `reserve_hosting`, `reserve_waiting`), отложенная
        копия остаётся; на гостевом экземпляре — `failed{why: guest}`."""

    @act(time="script")
    def restore_start(self, fp: Fingerprint) -> None:
        """Запустить подготовленное восстановление вне процесса агента: оно
        остановит службу, сольёт копию с текущим и запустит службу заново; итог
        прочтёт следующий старт. Отложенная копия убирается. Не подготовлено —
        `failed{why: no_file}`; уже запущено — `failed{why: running}`; не
        запустилось — `failed{why: launch}` (`data.detail`): подготовленное
        убрано (копия на месте восстановления, план, выпуск копии с подписью),
        отложенная копия остаётся; на гостевом экземпляре —
        `failed{why: guest}`."""

    @act
    def restore_drop(self, fp: Fingerprint) -> None:
        """Отказаться от отложенной копии: файл с ключами на диске и скачанный
        выпуск копии с подписью не задерживаются. Нет такой — ничего не делает."""

    # ── соседям и тактам своего процесса ──────────────────────────────────────
    @act
    def restore_done(self) -> RestoreDone | None:
        """Первый старт после восстановления: отказ и итог, оставленные им, —
        один раз (маркеры убираются). `None` — восстановления не было."""

    @act
    def event_mark(self, kind: EventKind, slot: SlotId | None = None) -> None:
        """Событие, после которого нужна свежая копия: копия снимется тактом,
        когда с последнего события пройдёт десять минут и подключения или смены
        ключей не будет. Без фразы и при выключенных копиях — ничего."""

    @act(time="script")
    def event_tick(self) -> list[CopyFact]:
        """Такт копии по событию: отметка созрела — копия снята (собранную, но не
        доставленную, — та же) и ушла почтой (`mailed`, отметка снята) или ждёт
        доставки в чат (`made` с `event_at`). Отметку снимает только доставка.
        На гостевом экземпляре — `failed{why: guest}`."""

    @act(time="script")
    def monthly(self, catchup: bool) -> list[CopyFact]:
        """Месячная копия: раз в месяц; `catchup` — догон на старте, только после
        назначенного момента месяца. Первый запуск только запоминает месяц.
        Копия ушла почтой — `mailed` (месяц закрыт), иначе `made`: месяц закроет
        `copy_delivered` этого же процесса (перезапуск до неё — месяц не закрыт,
        догон снимет копию заново). Фраза не задана — `missed` (`told` — о
        пропуске месяца уже сказано); идёт подключение или смена ключей — `busy`
        (повтор через минуты). На гостевом экземпляре — `failed{why: guest}`."""

    @act
    def copy_delivered(self, made_at: Moment, event_at: MarkAt | None = None, refused: bool = False) -> None:
        """Копия, отданная тактом (`made`), доставлена в чат администратора —
        или чат отверг её насовсем (`refused`: повтор того же файла впустую).
        Копия по событию (`event_at` из факта) — её отметка снята, если новых
        событий за это время не было. Месячная копия этого процесса (`made_at`
        из факта) — её месяц закрыт; доставленная (не отвергнутая) копия, снятая
        не раньше последнего события, закрывает и отметку события. Не
        доставлено — не звать: отметка и месяц ждут повтора. На гостевом
        экземпляре — `failed{why: guest}`."""

    @act
    def missed_told(self, month: Month) -> None:
        """О пропущенной месячной копии месяца `month` сказано: следующий
        `missed` этого месяца придёт с `told`. На гостевом экземпляре —
        `failed{why: guest}`."""

    @act
    def restore_wait_start(self, report: RestoreMerge) -> list[WaitFact]:
        """Итог восстановления доложен: ждать выхода на связь каждого слота, к
        которому применена копия. Слот, уже вышедший на связь, — сразу `back`.
        Пользователи у второго сервера или его — у меня —
        `failed{why: reserve_away | reserve_hosting}`; на гостевом экземпляре —
        `failed{why: guest}`."""

    @act
    def restore_wait_hello(self, slot: SlotId) -> list[WaitFact]:
        """Шлюз вышел на связь: `back` один раз, если его ждали."""

    @act
    def restore_wait_tick(self) -> list[WaitFact]:
        """Такт канала: кто не вышел за срок — `not_back` по разу на слот, дальше
        ожидание снято."""

    @act(time="script")
    def merge_return(self, cur: DbPath, base: DbPath, rep: DbPath, no_delete: bool,
                     mark: MergeMark | None = None) -> MergeReport:
        """Возврат пользователей с резерва: реплика `rep` сливается в живую базу
        `cur` на месте против снимка `base`; решения в это время никто не пишет:
        служба остановлена или вызывающий придержал задания решений.
        `no_delete` — `base` не настоящий снимок: удалённое на резерве не
        выводится; `mark` ложится той же транзакцией. Отказы с откатом:
        `failed{why: peer_former | unruled | orphans}`."""
