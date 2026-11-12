"""_ports.py — что копиям нужно от соседей, которые ещё в прежнем слое.

Слоты шлюзов (`Slots`), резерв (`Reserve`), почта (`Mail`), метка копии и её
сторожа (`Label`), выпуск копии на GitHub (`Release`), шифрование (`Crypt`),
файлы хоста (`Files`), служба хоста и конфиг интерфейса (`Host`), настройки
установки (`Setup`), место плана восстановления (`Site`, см. `plan`) и шаги самих копий, которые прежний слой даёт подменить на
своём экземпляре (`Hooks`). Память процесса — `Live`.

Каждая операция — ровно то, что зовёт тело; настройки, пути и подмены читаются в
момент вызова. Строки слотов — прежние объекты строк. Отказ соседа, который
уходил вызывающему, — исключением соседа как есть (`refuse` почты и выпуска
бросает прежний класс ошибки).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn, Protocol, Sequence

from awgbot.agent.backups.live import Live
from awgbot.agent.backups.plan import Site

Rec = dict[str, Any]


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


class Reserve(Protocol):
    def peer(self) -> Rec | None:
        """Строка пары серверов; пары (или резерва) нет — `None`."""

    def invite_live(self) -> bool:
        """Висит приглашение пары; резерва нет — ложь."""

    def refuse_if_away(self) -> None:
        """Отказ, пока пользователи на резерве; резерва нет — ничего."""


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

    def env_admin_id(self, raw_env: bytes | None) -> str: ...

    def step_refused(self, why: str, detail: str) -> str:
        """Отказ шага схемы над базой копии 4.x словами (`why` — код причины,
        `detail` — причина ядра с именами ключей)."""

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
        """Скачать выпуск со сверкой sha256; путь. Отказ — ошибкой обновлений как есть."""

    def refuse(self, text: str) -> NoReturn:
        """Отказ перехода — ошибкой обновлений с этими словами."""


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


class Host(Protocol):
    def awg_conf(self) -> str | None:
        """Конфиг интерфейса AWG сервера; не прочитан — `None`."""

    def spawn(self, argv: list[str], unit_prefix: str) -> None:
        """Процесс вне своей контрольной группы."""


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


class Hooks(Protocol):
    """Шаги копий, которые прежний слой даёт подменить на своём экземпляре."""

    def snapshot(self, path: Path) -> bytes | None: ...

    def make(self) -> list[str]: ...

    def rekey_busy(self) -> Any: ...

    def wait(self) -> Rec: ...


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
