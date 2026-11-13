"""
gwssh.py — SSH-доступ на шлюзе (раздел «🛡 SSH-доступ» бота шлюза,
`awg-bot ssh …`): прежние имена поверх модуля SSH-доступа агента шлюза
(`agent/gw/ssh/`).

Решает модуль: порт как факт (каждый такт, под замком — тем же, под которым
действия из чата и терминала пишут файл и таблицу), чужой владелец конфига,
фильтр снаружи, наборы с динамикой, событие «фильтр последовал за портом sshd».
Здесь — прежние ответы: отказы модуля (`failed{why}`) — `ServiceError` прежними
словами, отказ из-за чужого владельца конфига — `SshOwnerRefusal` с полями для
экрана, IPv6 — размеченными словами (`html`).
"""
from __future__ import annotations

import html as _html
from typing import NoReturn

from awgbot.agent.gw import model as gwm
from awgbot.agent.gw.ssh import keys as ssh_keys
from awgbot.domain.services import Notification, ServiceError
from awgbot.proto.errors import ApiError

_BAD_PORT = "порт — число от 1 до 65535"


def ipv6_refusal(tok: str) -> ServiceError:
    """Отказ IPv6-адреса в фильтре SSH: адрес моноширинным, как в итоге ввода.
    Текст уже размечен и экранирован (html=True) — обработчик не экранирует
    его второй раз."""
    err = ServiceError(f"<code>{_html.escape(tok, quote=False)}</code> — IPv6, а фильтр на шлюзе только IPv4")
    err.html = True
    return err


class SshOwnerRefusal(ServiceError):
    """Смена порта отказана: конфигом sshd владеет не бот. Экран рисует
    отказ по полям, а не по тексту исключения."""

    def __init__(self, owner, listening: int | None):
        super().__init__("sshd_config принадлежит " + (owner.kind or "?"))
        self.owner = owner
        self.listening = listening


def _said(e: ApiError) -> NoReturn:
    """Отказ модуля — прежними словами обёртки."""
    d = e.data
    why = d.get("why") if e.name == "failed" else None
    if why == gwm.FOREIGN_OWNER:
        from awgbot.infra import sshd
        port, listening = d.get("port"), d.get("listening")
        owner = sshd.SshdOwner(kind=str(d.get("kind") or ""), where=str(d.get("where") or ""),
                               port=None if port is None else int(port), detail=str(d.get("detail") or ""),
                               files=[str(f) for f in (d.get("files") or [])])
        raise SshOwnerRefusal(owner, None if listening is None else int(listening)) from None
    if why == gwm.IPV6:
        raise ipv6_refusal(str(d.get("token") or "")) from None
    words = {
        gwm.BAD_PORT: _BAD_PORT,
        gwm.SSHD_DOWN: "sshd не запущен — менять порт нечему",
        gwm.SAME: f"порт {d.get('port')} уже выбран текущий",
        gwm.BUSY: f"порт {d.get('port')} уже занят процессом {d.get('by')}",
        gwm.REASSERT: f"таблица не перевыставлена: {d.get('detail')}",
        gwm.TIMEOUT: ("обвязка перевыставляется дольше обычного — фильтр "
                      + ("включится" if d.get("on") else "выключится")
                      + ", когда она доработает; проверь 🩺 Здоровье через минуту"),
        gwm.OLD_PLUMBING: "Обвязка шлюза старого образца — «🚑 Восстановить»",
        gwm.NOT_ADDRESS: f"«{d.get('token')}» не адрес, не подсеть и не имя",
        gwm.EMPTY: "пусто: жду адрес, подсеть или имя",
    }
    if why in words:
        raise ServiceError(words[str(why)]) from None
    if why in (gwm.SSHD, gwm.GUARD):
        raise ServiceError(str(d.get("detail") or "")) from None        # sshd, служба хоста, таблица — их ответ
    raise ServiceError(e.name) from None


class GwSshMixin:
    _SSH_PORT_SEEN_KEY = "gw_ssh_port_seen"
    _SSH_STATIC_TTL = ssh_keys._SSH_STATIC_TTL
    _SSH_REASSERT_RETRY = ssh_keys._SSH_REASSERT_RETRY
    _ssh_lock = ssh_keys.LOCK                # тот же замок, что у модуля: один на процесс
    _ssh_last_reassert = float("-inf")   # monotonic: 0.0 на свежезагруженном шлюзе откладывал бы первый повтор

    def _ssh(self):
        # пакет шлюза собирает эту примесь у себя — его модули берутся в момент вызова
        from awgbot.domain.gateway.agentports_host import module
        return module(self, "ssh")

    def _ssh_static(self) -> tuple:
        return self._ssh().static()

    def invalidate_ssh_static(self) -> None:
        self._ssh().invalidate_static()

    # ── чтение ───────────────────────────────────────────────────────────────

    @staticmethod
    def _ssh_allow_split(env: dict) -> list[str]:
        return [t for t in env.get("SSH_ALLOW", "").split() if t]

    def ssh_allow_current(self) -> list[str]:
        """Адреса SSH снаружи, как записаны в firewall.env сейчас."""
        return self._ssh().allow_current()

    def ssh_port_fact(self, env: dict | None = None) -> tuple[int | None, list[int]]:
        """(порт, на котором слушает sshd | None — не запущен, все его порты)."""
        return self._ssh().port_fact(env)

    def _ssh_resolve(self, allow: list[str], env: dict) -> tuple[list[str], list[str], list[str]]:
        return self._ssh().resolve(allow, env)

    def ssh_screen(self, info: dict | None = None, fact: tuple | None = None,
                   conf: bool = True) -> dict:
        """Всё для раздела и панели одним снимком (info, fact — уже снятые тиком)."""
        return self._ssh().screen(info, fact, conf)

    # ── порт ─────────────────────────────────────────────────────────────────

    def ssh_port_busy(self, port: int) -> str:
        try:
            return self._ssh().port_busy(port)
        except ApiError as e:
            _said(e)

    def ssh_port_change(self, port: int) -> int:
        """Перевести таблицу и sshd на порт; владелец конфига — бот. Возвращает прежний порт."""
        try:
            return self._ssh().port_change(port)
        except ApiError as e:
            _said(e)

    # ── адреса снаружи и фильтр ──────────────────────────────────────────────

    def ssh_allow_add(self, raw: str) -> list[str]:
        """Добавить адреса снаружи: IP, подсеть или имя, через пробел/запятую."""
        try:
            return self._ssh().allow_add(raw)
        except ApiError as e:
            _said(e)

    def ssh_allow_remove(self, entry: str) -> list[str]:
        return self._ssh().allow_remove(entry)

    def ssh_filter_on(self) -> None:
        try:
            self._ssh().filter_on()
        except ApiError as e:
            _said(e)

    def ssh_filter_off(self) -> None:
        try:
            self._ssh().filter_off()
        except ApiError as e:
            _said(e)

    def _ssh_sync_sets(self, info: dict | None = None) -> dict:
        return self._ssh().sync_sets(info)

    # ── тик ──────────────────────────────────────────────────────────────────

    def ssh_reconcile(self, info: dict | None = None, fact: tuple | None = None) -> list[Notification]:
        """Порт как факт и наборы с динамикой. Ответ — прежней формы, пустой
        перечень: сказано событием очереди."""
        self._ssh().reconcile(info, fact)
        return []

    def _ssh_port_followed(self, cur: str, port: int, ok: bool) -> None:
        self._ssh().port_followed(cur, port, ok)

    def ssh_checks(self, info: dict | None, fact: tuple | None = None) -> list:
        """Проверки монитора: таблица держит порт sshd; фильтр снаружи (если включён) стоит."""
        return self._ssh().checks(info, fact)
