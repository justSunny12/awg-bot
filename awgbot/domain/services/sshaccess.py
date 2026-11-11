"""
sshaccess.py — порт входа на сервере (README §6b, «🅿️ Изменить порт»): прежние
имена поверх модуля агента `sshaccess`.

Решает модуль: смена порта с проверками, расхождение порта sshd с настройкой,
«вход открыт всем». Здесь — прежние ответы: отказы — `ServiceError` прежними
словами, отказ из-за чужого владельца конфига — `SshOwnerRefusal` с полями для
экрана, намерения такта — уведомления администратору.

Гостевой экземпляр sshd хоста не трогает: модуля у него нет, ответы — те же,
что давал фасад sshd на гостевом экземпляре.
"""
from __future__ import annotations

import html

from awgbot.agent.sshaccess import store as ssh_store
from awgbot.agent.sshaccess.model import BUSY, FOREIGN_OWNER, SAME, SshNote
from awgbot.common import config
from awgbot.common import settings
from awgbot.domain.services.types import ServiceError
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

_BAD_PORT = "порт — число от 1 до 65535"
_NAMES_SHOWN = 5


def _detail(e: ApiError) -> str:
    """Ответ службы хоста или sshd, пришедший в отказе модуля."""
    return str(e.data.get("detail") or e.name)


class SshAccessMixin:
    # ключи отметок такта — у хранилища модуля
    _SSH_DRIFT_KEY = ssh_store.DRIFT_SEEN
    _SSH_OPEN_KEY = ssh_store.OPEN_SEEN

    def _ssh(self):
        """Модуль порта входа; у гостевого экземпляра его нет."""
        return self.agent.sshaccess

    # ── порт SSH (кнопка «Изменить порт») ────────────────────────────────────
    # Порт живёт в настройках (его фильтрует таблица) и в sshd; из чата
    # меняются оба — порядок и откат у модуля.

    def ssh_port_busy(self, port: int) -> str:
        """Имя процесса, который слушает порт («?» — есть сокет, имя не
        видно); пусто — свободен. Свой текущий порт — тоже «занят»: sshd на
        нём и стоит."""
        from awgbot.infra import sshd
        if not sshd.valid_port(port):
            raise ServiceError(_BAD_PORT)
        ssh = self._ssh()
        if ssh is None:
            raise ServiceError(sshd.GUEST_REFUSED)
        try:
            return ssh.port_busy(Port(int(port)))
        except ApiError as e:
            raise ServiceError(_detail(e)) from None

    def ssh_owner(self):
        """Кто владеет sshd_config на сервере (OMV здесь не бывает, но
        cloud-образы и конфиг-менеджеры — да). Живьём: дёшево (чтение файлов).
        Не узнать (служба хоста не ответила) — `SshdError`, а не «владельца нет»."""
        from awgbot.infra import sshd
        ssh = self._ssh()
        if ssh is None:
            raise sshd.SshdError(sshd.GUEST_REFUSED)
        try:
            got = ssh.owner()
        except ApiError as e:
            raise sshd.SshdError(_detail(e)) from None
        return sshd.SshdOwner(got.kind, got.where, None if got.port is None else int(got.port), got.detail,
                              list(got.files))

    def ssh_port_change(self, port: int) -> int:
        """Перевести sshd и фильтр на порт. Возвращает прежний порт. Конфигом
        sshd владеет другая программа — отказ `SshOwnerRefusal`: она перепишет
        файл при первой своей генерации, и порт вернётся."""
        from awgbot.infra import sshd
        port = int(port)
        if not sshd.valid_port(port):
            raise ServiceError(_BAD_PORT)
        ssh = self._ssh()
        if ssh is None:
            raise ServiceError(sshd.GUEST_REFUSED)
        try:
            return int(ssh.port_change(Port(port)))
        except ApiError as e:
            why = e.data.get("why") if e.name == "failed" else None
            if why == FOREIGN_OWNER:
                from awgbot.domain.gwssh import SshOwnerRefusal
                listening = e.data.get("listening")
                owner = sshd.SshdOwner(kind=str(e.data.get("kind") or ""), where=str(e.data.get("where") or ""))
                raise SshOwnerRefusal(owner, None if listening is None else int(listening)) from None
            if why == SAME:
                raise ServiceError(f"порт {port} уже выбран текущий") from None
            if why == BUSY:
                raise ServiceError(f"порт {port} уже занят процессом {e.data.get('by')}") from None
            raise ServiceError(_detail(e)) from None

    # ── порт как факт на сервере: сверка, не следование ──────────────────────

    def ssh_port_drift(self) -> dict:
        """{'listening': int|None, 'conf': int, 'ports', 'drift', 'known'} —
        расхождения нет, если sshd слушает порт из conf или не запущен.
        `known` ложь — порты не прочитаны (служба хоста не ответила): это не
        «sshd не запущен», тик по такому ответу ничего не решает."""
        ssh = self._ssh()
        if ssh is None:
            conf = int(settings.get_int("app.network.ssh_port", config.SSH_PORT))
            return {"listening": None, "conf": conf, "ports": [], "drift": False, "known": False}
        fact = ssh.port()
        return {"listening": None if fact.listening is None else int(fact.listening), "conf": int(fact.conf),
                "ports": [int(p) for p in fact.ports], "drift": fact.drift, "known": fact.known}

    def ssh_port_drift_notes(self) -> list:
        """Тик: порт sshd ≠ conf → при чужом владельце следовать (conf →
        хук пересобирает таблицу), иначе — предупредить один раз на значение."""
        ssh = self._ssh()
        return [] if ssh is None else [self._ssh_note(n) for n in ssh.drift_tick()]

    def firewall_open_notes(self) -> list:
        """Тик: фильтр включён, в списке только имена, ни одно не резолвится,
        и прежних адресов в файле таблицы нет — таблица открыла SSH снаружи
        всем. Сказать один раз на состав имён; адреса появились — отметку снять."""
        ssh = self._ssh()
        return [] if ssh is None else [self._ssh_note(n) for n in ssh.open_tick()]

    @staticmethod
    def _ssh_note(note: SshNote):
        from awgbot.domain.services import Notification
        if note.what == "port_followed":
            who = "OMV" if note.owner == "omv" else "другой процесс"
            return Notification(config.ADMIN_ID,
                                f"🛡 Порт SSH на сервере изменился: <code>{note.conf}</code> → <code>{note.listening}</code> "
                                f"(задал {who}). Фильтр переведён на новый порт. Если снаружи стоит "
                                "файервол провайдера — открой в нём новый порт", critical=False,
                                kind=ev.evt_firewall_ssh_port_followed)
        if note.what == "port_locked":
            return Notification(config.ADMIN_ID,
                                f"⚠️ <code>sshd</code> слушает порт <code>{note.listening}</code>, а фильтр держит "
                                f"<code>{note.conf}</code> — вход снаружи и из туннеля закрыт. Нажми «🅿️ Изменить порт» → "
                                f"<code>{note.listening}</code> или верни <code>sshd</code> на <code>{note.conf}</code>",
                                critical=True, kind=ev.evt_firewall_ssh_port_locked)
        bad = list(note.names)
        names = ", ".join(f"<code>{html.escape(n)}</code>" for n in bad[:_NAMES_SHOWN]) + (
            f" [+{len(bad) - _NAMES_SHOWN}]" if len(bad) > _NAMES_SHOWN else "")
        return Notification(config.ADMIN_ID,
                            f"⚠️ Фильтр снаружи: доменные имена из списка адресов не резолвятся ({names}), сохранённых "
                            "IP-адресов нет.\nSSH-доступ временно открыт для любых адресов (вход только по ключам). "
                            "Проверь DNS сервера или добавь адрес: ⚙️ Настройки → 🛡 SSH-доступ → «➕ Адрес»",
                            critical=False, kind=ev.evt_firewall_ssh_open_to_all)
