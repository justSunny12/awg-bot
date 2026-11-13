"""_ports.py — что копиям нужно от соседей, которые ещё в прежнем слое.

Слоты шлюзов (`Slots`), резерв (`Reserve`), почта (`Mail`), метка копии и её
сторожа (`Label`), выпуск копии на GitHub (`Release`), шифрование (`Crypt`),
файлы хоста (`Files`), служба хоста и конфиг интерфейса (`Host`), настройки
установки (`Setup`), место плана восстановления (`Site`, см. `plan`) и шаги самих копий, которые прежний слой даёт подменить на
своём экземпляре (`Hooks`). Память процесса — `Live`. Общие для пары имена строк
(`PairRows`, см. `merge/_ports`) — слиянию возврата с резерва.

Операциям договора, собранным из тел, нужно сверх того: код отказа по словам
соседа (исход правила приёма — `Label.verdict`, отказ перехода — `Release.why`),
отказ резерва данными (`Reserve.refusal`, `Reserve.waiting`), бот шлюза (`Slots.bot`), замок
установки (`Host.install_busy`), гостевой экземпляр и назначенный момент месяца
(`Setup`), письмо с копией прежними словами и флаг «восстановление запущено»
этого процесса (`Hooks`), файл копии дескриптором (`Files.open_read`). Такты
копий (`event_tick`, `monthly`, `copy_delivered`) идут шагами, которые прежний
слой даёт подменить: канал, отметка события, её файл и закрытие — `Hooks`.

Каждая операция — ровно то, что зовёт тело; настройки, пути и подмены читаются в
момент вызова. Строки слотов — прежние объекты строк. Отказ соседа, который
уходил вызывающему, — исключением соседа как есть (`refuse` почты и выпуска
бросает прежний класс ошибки).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn, Protocol, Sequence

from awgbot.agent.backups._accept import Verdict
from awgbot.agent.backups.live import Live
from awgbot.agent.backups.merge._ports import PairRows
from awgbot.agent.backups.plan import Site

Rec = dict[str, Any]

# подпись скачанного выпуска копии: `Release.fetch` кладёт её рядом с архивом под этим хвостом,
# и убирать выпуск — значит убирать обоих (подпись без архива — мусор в каталоге копий)
SIG_SUFFIX = ".sig"


class Slots(Protocol):
    """Слоты шлюзов — прежний слой базы и линка."""

    def gateways(self) -> Sequence[Any]:
        """Строки слотов по номеру."""

    def gateway(self, slot: int) -> Any: ...

    def name(self, gw: Any) -> str:
        """Имя слота для человека (имя устройства шлюза)."""

    def seen(self, slot: int) -> str:
        """Когда шлюз последний раз выходил на связь; не выходил — пусто."""

    def keep(self, slot: int) -> Rec:
        """Удержание настроек шлюза (блок `keep1`); нет — пустой словарь."""

    def session(self, slot: int) -> Any:
        """Сессия канала слота в этом процессе; нет (или канала нет вовсе) — ложь."""

    def caps(self, slot: int) -> Sequence[str]: ...

    def join_busy(self) -> tuple[int, str] | None:
        """Слот, который сейчас подключается командой, и его имя; нет — `None`."""

    def rekey_active(self, slot: int) -> bool: ...

    def bot(self, slot: int) -> str:
        """Имя бота шлюза слота — для ссылки на его чат; слота нет или бот неизвестен — пусто."""

    def no_bot(self, slot: int) -> bool:
        """У шлюза слота своего бота нет; слота нет или узнать нечем — ложь (как у шлюза с ботом)."""


class Reserve(Protocol):
    def peer(self) -> Rec | None:
        """Строка пары серверов; пары (или резерва) нет — `None`."""

    def invite_live(self) -> bool:
        """Висит приглашение пары; резерва нет — ложь."""

    def refuse_if_away(self) -> None:
        """Отказ, пока пользователи на резерве; резерва нет — ничего."""

    def refusal(self) -> Rec | None:
        """Тот же отказ данными договора (`why`, `peer`) — в том же порядке
        условий; отказа нет (или резерва нет) — `None`."""

    def refuse_if_waiting(self) -> None:
        """Отказ восстановлению, пока ждём правки журнала: мои правки ещё
        переносятся ко второму серверу или жду его журнал после потери связи —
        те же условия и тот же порядок, что у отказа обновления, словами
        восстановления; резерва нет — ничего."""

    def waiting(self) -> Rec | None:
        """Тот же отказ данными договора (`why`, `wait`, `peer`); не ждём (или
        резерва нет) — `None`."""


class Mail(Protocol):
    def account(self) -> Any:
        """Ящик почты; не настроен — `None`."""

    def send(self, account: Any, to: str, subject: str, body: str, attachments: list[tuple[str, bytes]]) -> None:
        """Письмо; отказ — ошибкой почты как есть."""

    def mark_ok(self) -> None:
        """Почта ушла: отметка «ящик работает»."""

    def refuse(self, text: str) -> NoReturn:
        """Отказ отправки — ошибкой почты с этими словами."""


class Label(Protocol):
    """Метка копии (`state/backup-meta.json`) и её сторожа."""

    def build(self, role: str) -> Rec: ...

    def read(self, plain: bytes) -> Rec | None: ...

    def check(self, label: Rec | None, *, admin_id_copy: str, chat: bool, db: bytes | None = None) -> str:
        """Пусто — годится, иначе причина словами. `db` — база копии байтами: шаг
        схемы по её заголовку и администратор копии (сверяется с здешним из чата)."""

    def verdict(self, label: Rec | None, *, admin_id_copy: str, chat: bool, db: bytes | None = None) -> Verdict:
        """Тот же исход правила, что у `check`, — кодом."""

    def words(self, verdict: Verdict) -> str:
        """Исход правила словами — те же, что отдаёт `check`."""

    def env_admin_id(self, raw_env: bytes | None) -> str: ...

    def step_refused(self, why: str, detail: str, keys: Sequence[str] = ()) -> str:
        """Отказ шага схемы над базой копии 4.x словами (`why` — код причины,
        `detail` — причина ядра с именами ключей; `keys` — те же ключи
        состояния без владельца списком: словам они не нужны, коду отказа —
        да)."""

    def installed_digest(self) -> str: ...

    def root_dir(self) -> str:
        """Каталог выданных шлюзовых сторон линков."""


class Release(Protocol):
    """Переход на выпуск копии — набор обновлений прежнего слоя."""

    def meta_cache(self) -> Any:
        """Кэш метаданных проверки обновлений; его нет — `None`."""

    def plan(self, label: Rec, *, meta_cache: Any, installed_release: bool) -> Rec: ...

    def public(self, rel: Rec) -> Rec: ...

    def same(self) -> str:
        """Вид «та же версия»."""

    def fetch(self, rel: Rec) -> str:
        """Скачать выпуск со сверкой sha256; путь. Подпись выпуска, если она у
        него есть, — рядом (`<путь>` + `SIG_SUFFIX`). Отказ — ошибкой обновлений
        как есть."""

    def refuse(self, text: str) -> NoReturn:
        """Отказ перехода — ошибкой обновлений с этими словами."""

    def why(self, text: str, version: str) -> tuple[str, Rec] | None:
        """Код отказа перехода на выпуск `version` по его словам и данные к нему
        (`generation` и `here`, `requires`); слова не узнаны — `None`."""


class Crypt(Protocol):
    def magic(self) -> bytes:
        """Подпись шифрованной копии в начале файла."""

    def mode(self, blob: bytes) -> str:
        """Режим шифрования («passphrase» | «random»); не копия — `ValueError`."""

    def encrypt(self, raw: bytes, kwargs: Rec) -> bytes: ...

    def decrypt(self, blob: bytes, kwargs: Rec) -> bytes: ...


class Files(Protocol):
    """Файлы хоста: копии, отложенный вопрос, маркеры восстановления, настройки."""

    def read(self, path: Path) -> bytes:
        """Отказ — `OSError`."""

    def read_text(self, path: Path) -> str:
        """UTF-8; отказ — `OSError`."""

    def glob(self, folder: Path, pattern: str) -> list[Path]:
        """Имена каталога по образцу (`Path.glob`)."""

    def conf_yamls(self, conf_dir: Path) -> list[str]:
        """Файлы настроек `*.yaml` каталога по алфавиту (скрытые — нет)."""

    def mtime(self, path: Path) -> float:
        """Отказ — `OSError`."""

    def exists(self, path: str | Path) -> bool:
        """Как `os.path.exists`: пустая строка — нет файла."""

    def mkdir(self, path: Path, mode: int | None = None) -> None:
        """С родителями; есть — ничего."""

    def write_new(self, path: Path, data: bytes) -> None:
        """Создать или обрезать с правами 0600 с первого байта."""

    def write_text(self, path: Path, text: str) -> None: ...

    def write_private(self, path: Path, data: bytes) -> None:
        """Атомарно, 0600 с первого байта."""

    def chmod(self, path: Path, mode: int) -> None: ...

    def unlink(self, path: Path) -> None:
        """Отказ — `OSError`."""

    def open_read(self, path: Path) -> int:
        """Дескриптор файла на чтение, ссылка на месте файла — отказ; отказ — `OSError`."""


class Host(Protocol):
    def backup_files(self, main: str, links: Sequence[str], pair: str | None) -> list[tuple[str, bytes]]:
        """Файлы хоста с ключами для копии — (имя в копии, байты) по порядку:
        конфиг интерфейса сервера `main` (`awg/<имя>.conf`), по каждому линку из
        `links` его шлюзовая сторона (`root/gw-<линк>.conf`) и сторона сервера
        (`awg/<линк>.conf`), линк пары `pair`. Файла нет — его нет и в ответе;
        файл есть, а не прочитан, или служба хоста не ответила — исключение:
        копия без него выглядела бы полной."""

    def restore(self, copy: str, release: str, version: str) -> None:
        """`awg-bot restore --yes` у службы хоста — временным юнитом вне групп
        процессов частей: файл копии, скачанный выпуск копии (пусто — перехода
        нет) и его версия (пусто — не названа). Ответ — когда юнит поставлен;
        не поставлен или отказано — исключение со словами для человека."""

    def install_busy(self) -> bool:
        """Замок установки занят: идёт обновление, фиксация или откат."""


class Setup(Protocol):
    """Настройки установки и пути — читаются при каждом обращении."""

    def db_path(self) -> Path: ...

    def db_file(self) -> str | None:
        """Файл базы, над которой собран прежний слой; без базы — `None`."""

    def conf_dir(self) -> Path: ...

    def env_path(self) -> Path | None: ...

    def backup_dir(self) -> Path: ...

    def data_dir(self) -> Path: ...

    def base_dir(self) -> Path: ...

    def awg_dir(self) -> str: ...

    def awg_interface(self) -> str: ...

    def backup_enabled(self) -> bool: ...

    def backup_channel(self) -> Any:
        """Выбранный канал копий, как записан в настройках."""

    def event_settle_s(self) -> int:
        """Сколько ждать с последнего события до копии."""

    def restore_wait_min(self) -> int:
        """Сколько минут ждать шлюзы после восстановления."""

    def schema(self) -> Sequence[str]:
        """Операторы свежей схемы базы — шагу схемы над базой копии 4.x (те же,
        что получает шаг при обновлении)."""

    def guest(self) -> bool:
        """Это гостевой экземпляр второго сервера."""

    def planned_passed(self) -> bool:
        """Назначенный момент месячной копии в этом месяце уже прошёл (день и
        час — из настроек)."""


class Hooks(Protocol):
    """Шаги копий, которые прежний слой даёт подменить на своём экземпляре."""

    def snapshot(self, path: Path) -> bytes | None: ...

    def make(self) -> list[str]: ...

    def rekey_busy(self) -> Any: ...

    def wait(self) -> Rec: ...

    def channel(self) -> str:
        """Куда уходит копия по расписанию: `email` | `telegram`."""

    def event_take(self) -> Rec | None:
        """Отметка события, по которой пора снимать копию; нет или рано — `None`."""

    def event_paths(self, due: Rec) -> list[str]:
        """Файл копии по отметке: собранный, но не доставленный, — тот же."""

    def event_done(self, at: str) -> None:
        """Копия по отметке `at` доставлена (или отвергнута насовсем)."""

    def event_covered(self, made_at: str) -> None:
        """Доставлена копия, снятая в `made_at`: отметка события до неё закрыта."""

    def mail_copy(self, paths: list[str], due: Rec | None) -> None:
        """Копия — письмом на свой ящик прежними словами (`due` — отметка копии
        по событию, `None` — месячная); не ушло — исключение соседа как есть."""

    def mail_now(self, paths: list[str]) -> str:
        """Копия кнопкой «Сделать сейчас» — письмом на свой ящик теми же словами,
        что у кнопки. Пусто — ушло; отказ почты — его слова (кнопка говорит их
        человеку и в чат файл не шлёт); иной отказ — исключение как есть."""

    def running(self) -> bool:
        """Восстановление в этом процессе уже запущено (или готовится)."""

    def running_set(self, on: bool) -> None: ...


@dataclass(frozen=True)
class Ports:
    slots: Slots
    reserve: Reserve
    mail: Mail
    label: Label
    release: Release
    crypt: Crypt
    files: Files
    host: Host
    setup: Setup
    hooks: Hooks
    site: Site
    live: Live
    rows: PairRows                     # общие для пары имена строк — слиянию возврата (`merge/_ports`)
