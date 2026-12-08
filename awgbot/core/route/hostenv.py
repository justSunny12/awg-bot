"""hostenv.py — значения обвязки маршрутизации хоста: принятый образ `route.host` и его производное — файл
окружения юнита закрепления обвязки (`/etc/awg-bot/core/routing.env`, root, 0600).

Значения называет агент (подсеть пользователей, адреса DNS устройств, адрес резолвера администратора,
интерфейс AWG): у скриптов обвязки своих умолчаний нет, а прежний файл настроек установки больше никто не
пишет. Юнит закрепления зовёт скрипт при загрузке без агента — поэтому значения лежат файлом, который
systemd читает сам. Источник истины — образ, файл — его отпечаток: правка руками или возврат каталога
настроек снимком данных разводят их, и такт переписывает файл по образу (иначе юнит на следующей загрузке
поставил бы правила не для той подсети).

Значения идут в файл, который оболочка и systemd читают от root, поэтому форма каждого проверяется здесь
ещё раз, у текста, — и у образа, прочитанного с диска.
"""
from __future__ import annotations

import ipaddress
import logging
import re
from typing import Any, Callable, Final

from awgbot.core.desired import Desired
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host, read_failed, write_failed
from awgbot.core.route.model import HostParams
from awgbot.proto.errors import invalid

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "route.host"
ENV_FILE: Final = "routing.env"
READ_MAX: Final = 4096
_IFNAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,14}")
# переменные окружения скриптов обвязки: ключ образа → имя
NAMES: Final = (("subnet", "CLIENT_SUBNET"), ("dns1", "CLIENT_DNS_ADDR"), ("dns2", "CLIENT_DNS2_ADDR"),
                ("admin_dns", "ADMIN_DNS"), ("iface", "AWG_IF"))
ENV_NAMES: Final = tuple(name for _, name in NAMES)
HEAD: Final = "# Сгенерировано службой хоста awg-bot. Правки будут перезаписаны.\n"


def _net(text: object) -> str:
    if not isinstance(text, str) or str(ipaddress.IPv4Network(text, strict=True)) != text:
        raise ValueError("подсеть не в записи CIDR")
    return text


def _addr(text: object) -> str:
    if not isinstance(text, str) or str(ipaddress.IPv4Address(text)) != text:
        raise ValueError("адрес не в каноническом виде")
    return text


def _iface(text: object) -> str:
    if not isinstance(text, str) or _IFNAME.fullmatch(text) is None:
        raise ValueError("имя интерфейса не по форме")
    return text


_TOLD: set[str] = set()                                  # лишние ключи образа, о которых журнал уже сказал
_NOTHING: Final = object()                               # образа не по форме журнал ещё не называл


def env_of(body: Any) -> dict[str, str]:
    """Окружение скриптов из образа; образ не по форме — `ValueError`. Лишний ключ (образ записал код другого
    выпуска) пропускается строкой журнала, раз на ключ, — как хранимое у кодека провода."""
    if not isinstance(body, dict) or not {key for key, _ in NAMES} <= set(body):
        raise ValueError("образ значений обвязки не по форме")
    for key in set(body) - {key for key, _ in NAMES}:
        if key not in _TOLD:
            _TOLD.add(key)
            log.warning("образ значений обвязки маршрутизации: ключ %s этому коду не известен — пропускаю", key)
    # адреса DNS устройств — только IPv4, как у формы провода: образ с диска (откат, правка руками) иначе
    # пронёс бы в файл root адрес, которого агент дать не может
    out = {"CLIENT_SUBNET": _net(body["subnet"]), "CLIENT_DNS_ADDR": _addr(body["dns1"]),
           "ADMIN_DNS": _addr(body["admin_dns"]), "AWG_IF": _iface(body["iface"])}
    if body["dns2"] is not None:
        out["CLIENT_DNS2_ADDR"] = _addr(body["dns2"])
    return out


def body_of(params: HostParams) -> dict[str, Any]:
    """Образ из значений агента; значение не по форме — `invalid`."""
    body = {"subnet": str(params.subnet), "dns1": str(params.dns1),
            "dns2": None if params.dns2 is None else str(params.dns2),
            "admin_dns": str(params.admin_dns), "iface": str(params.iface)}
    try:
        env_of(body)
    except ValueError:
        raise invalid("params", "shape") from None
    return body


def render(env: dict[str, str]) -> str:
    """Текст файла окружения: строка `ИМЯ=значение` на переменную, в порядке `NAMES`."""
    return HEAD + "".join(f"{name}={env[name]}\n" for _, name in NAMES if name in env)


class HostEnv:
    def __init__(self, host: Host, desired: Desired, *, path: str) -> None:
        """`path` — файл окружения юнита закрепления обвязки."""
        self._host: Final = host
        self._desired: Final = desired
        self._path: Final = path
        self._lock: Final = Gate("route.host")
        self._listeners: list[Callable[[], None]] = []
        self._told: object = _NOTHING                 # образ не по форме, о котором журнал уже сказал

    def listen(self, fn: Callable[[], None]) -> None:
        """`fn` зовётся после принятия нового образа, вне замка: таблица перехвата DNS — у её модуля."""
        self._listeners.append(fn)

    def env(self) -> dict[str, str] | None:
        """Окружение скриптов из принятого; не принимали или образ не читается — `None`."""
        held = self._desired.get(RESOURCE)
        if held is None:
            return None
        try:
            got = env_of(held.body)
        except (ValueError, TypeError):
            # раз на образ: такт зовёт сюда каждый круг, а образ лежит, пока агент не пришлёт новые значения
            if held.body != self._told:
                self._told = held.body
                log.error("принятые значения обвязки маршрутизации не по форме — считаю, что их нет")
            return None
        self._told = _NOTHING
        return got

    # ── команда ──────────────────────────────────────────────────────────────
    def put(self, params: HostParams) -> bool:
        body = body_of(params)
        text = render(env_of(body))
        with self._lock:
            held = self._desired.get(RESOURCE)
            if held is not None and held.body == body:
                if self._read() != text:              # файл могли править — он приводится, образ тот же
                    self._write(text)
                return False
            self._desired.put(RESOURCE, body, (held.gen if held is not None else 0) + 1,
                              lambda _held: self._write(text))
        for fn in self._listeners:
            try:
                fn()
            except Exception as e:                    # noqa: BLE001 — образ принят; отставшее доставит такт
                log.warning("после смены значений обвязки маршрутизации: %s", e)
        return True

    # ── такт ─────────────────────────────────────────────────────────────────
    def check(self) -> None:
        """Файл окружения разошёлся с принятым (правили руками, вернули снимком, сняли) — переписать.
        Замок занят командой — такт пропускает круг."""
        with self._lock.idle() as free:
            if not free:
                return
            env = self.env()
            if env is None:
                return
            text = render(env)
            if self._read() != text:
                log.warning("файл окружения обвязки маршрутизации разошёлся с принятым — возвращаю")
                self._write(text)

    # ── хост ─────────────────────────────────────────────────────────────────
    def _read(self) -> str | None:
        try:
            return self._host.read(self._path, limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(self._path, e) from None

    def _write(self, text: str) -> None:
        try:
            self._host.write(self._path, text.encode("utf-8"), mode=0o600)
        except OSError as e:
            raise write_failed(self._path, e) from None


__all__ = ["ENV_FILE", "ENV_NAMES", "NAMES", "RESOURCE", "HostEnv", "body_of", "env_of", "render"]
