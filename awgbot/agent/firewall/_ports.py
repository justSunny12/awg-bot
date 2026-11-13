"""_ports.py — что модулю firewall нужно от службы хоста и прежнего слоя."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, ContextManager, Final, Protocol, Sequence

from awgbot.agent.firewall.spec.sources import Sources
from awgbot.core.fw.model import HostPut, HostSpec, HostState, SetLive


class Refused(Exception):
    """Служба хоста не ответила или отказала. `code` — вид её отказа
    (`unavailable`, `busy`, `invalid`, `failed`); `why` — причина, если названа
    (`argument` — просьба не по договору, до службы хоста не дошла); `detail` —
    её слова (команда и хвост вывода); `op` — какая её операция отказала
    (`host_put`, `host_try`, `host_try_end`, `host_state`, `host_set`, `gate`)."""

    def __init__(self, code: str, why: str = "", detail: str = "", op: str = "") -> None:
        super().__init__(f"{op or 'core'}: {code}{' (' + why + ')' if why else ''}{' — ' + detail if detail else ''}")
        self.code: Final = code
        self.why: Final = why
        self.detail: Final = detail
        self.op: Final = op


class Core(Protocol):
    """Таблица файервола у службы хоста; любой её отказ — `Refused`."""

    def host_put(self, spec: HostSpec) -> HostPut: ...

    def host_try(self, spec: HostSpec, seconds: int) -> None: ...

    def host_try_end(self) -> bool: ...

    def host_state(self) -> HostState: ...

    def host_set(self, name: str) -> SetLive:
        """Набор таблицы со слов ядра."""


class Settings(Protocol):
    """Настройки файервола установки — пишет прежний слой (модулю они закрыты)."""

    def allow(self) -> list[str]:
        """Список входа, как записан."""

    def enabled(self) -> bool: ...

    def put(self, *, allow: Sequence[str] | None = None, enabled: bool | None = None,
            open_tcp: Sequence[int] | None = None, open_udp: Sequence[int] | None = None) -> None:
        """Записать названное. Список входа и «фильтр включён» наблюдатель
        настроек второй постановкой не сопровождает — таблицу ставит сам модуль.
        Прочие порты — сопровождает: по ним таблицу модуль не ставит."""


class Host(Protocol):
    """Прочее о хосте: текст таблицы, файл загрузки, вторые владельцы правил, прежние ворота."""

    def table(self, spec: HostSpec) -> str:
        """Текст таблицы по спецификации — как его поставит служба хоста."""

    def in_file(self, spec: HostSpec) -> bool:
        """Файл загрузки совпадает с текстом этой спецификации."""

    def ufw(self) -> bool: ...

    def firewalld(self) -> bool: ...

    def gate_retire(self) -> bool:
        """Снять прежние ворота входа из туннеля; `True` — что-то снято. Отказ — `Refused`."""


class Around(Protocol):
    """Соседи действий фильтра — порт сборки. Отказ соседа действие не отменяет:
    порт сам пишет строку журнала, сосед досведёт своим тактом."""

    def own(self) -> ContextManager[object]:
        """Подтверждение пробы целиком — своя правка настроек: наблюдатель
        настроек второй постановкой таблицу за модулем не ставит."""

    def admin_ips(self) -> None:
        """Список входа сменился — шлюзам сразу (канал конфигурации), а не тактом сверки."""

    def filter_moved(self) -> None:
        """Фильтр включён или выключен — «SMB в туннеле» за ним сразу, а не тактом:
        без фильтра его записи увидели бы все пользователи."""


@dataclass(frozen=True)
class Conf:
    trial_seconds: int = 180                             # срок пробы, если вызывающий не назвал


@dataclass(frozen=True)
class Ports:
    """`resolve` — чем разрешать имена списка входа (не названо — резолв модуля
    с кэшем процесса). `around` — соседи действий (не названы — действия без
    соседей: так у команды терминала, чей процесс соседей не держит)."""
    core: Core
    sources: Sources
    settings: Settings
    host: Host
    conf: Callable[[], Conf]
    resolve: Callable[[str], Sequence[str]] | None = None
    around: Around | None = None
