"""_net.py — сеть модуля updates наружу: GET к GitHub (список выпусков, метаданные, архив поставки, подпись).

Только IPv4 (`common/net4`: соединение 5 с с повтором по адресам, ожидание каждой порции ответа — не дольше `TIMEOUT_S`, тело
целиком — не дольше `BODY_S`: архив на зажатом канале идёт минуты, но не бесконечно). Сетевая
неудача (нет соединения, срок, обрыв посреди тела) — повтор до `ATTEMPTS` раз: запрос идемпотентный, а потеря
части SYN на аплинке иначе роняла бы ступень обновления на ровном месте. Ответ HTTP с кодом ошибки — без
повторов. Исчерпанный лимит API GitHub (60 запросов в час на адрес — у сервера он общий со шлюзами за NAT) —
со временем сброса в тексте отказа, чтобы не стучать зря. Отказ — `UpdateError` с текстом для журнала.

Модуль ходит в сеть только через порт `Net`: клиент процесса создаёт сборка роли (`GitHub()`), подставной —
аргументом сборки.
"""
from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Final, Mapping, Protocol

from awgbot.agent.updates.github.release import UpdateError
from awgbot.common import net4

TIMEOUT_S: Final = 10.0                # правило проекта: наружу — не дольше 10 с
ATTEMPTS: Final = 3                    # попыток на запрос: аплинк может терять часть SYN
BODY_S: Final = 300.0                  # тело ответа целиком: струйка без обрыва иначе держала бы поток ступени часами
CHUNK: Final = 1 << 16
RETRY_PAUSE_S: Final = 1.0
USER_AGENT: Final = "awg-bot-updater"


@dataclass(frozen=True)
class Reply:
    """Ответ GitHub: тело и заголовки (ключи — строчными)."""
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


class Net(Protocol):
    def get(self, url: str, accept: str) -> Reply:
        """GET; неудача — `UpdateError`."""
        ...


class GitHub:
    """Клиент процесса над `net4.urlopen`. `sleep` — пауза между попытками, `monotonic` — часы срока тела (тестам —
    свои)."""

    def __init__(self, sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self._sleep: Final = sleep
        self._monotonic: Final = monotonic

    def _body(self, resp: Any) -> bytes:
        """Тело порциями под общим сроком; обрыв посреди тела — `IncompleteRead`, как у чтения целиком."""
        edge = self._monotonic() + BODY_S
        out = bytearray()
        while part := resp.read1(CHUNK):
            out += part
            if self._monotonic() > edge:
                raise TimeoutError(f"ответ не дочитан за {BODY_S:g} с")
        short = getattr(resp, "length", None)
        if short:
            raise http.client.IncompleteRead(bytes(out), int(short))
        return bytes(out)

    def get(self, url: str, accept: str) -> Reply:
        req = urllib.request.Request(url)
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", USER_AGENT)
        host = urllib.parse.urlsplit(url).hostname or url                    # какой запрос повис — в причине
        last: Exception | None = None
        for attempt in range(1, ATTEMPTS + 1):
            try:
                with net4.urlopen(req, timeout=TIMEOUT_S) as resp:
                    body = self._body(resp)
                    raw = getattr(resp, "headers", None)
                    headers = {str(k).lower(): str(v) for k, v in raw.items()} if raw is not None else {}
                    return Reply(body, headers)
            except urllib.error.HTTPError as e:
                raise UpdateError(_http_error(e, host)) from None
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
                # HTTPException — обрыв посреди тела (IncompleteRead) и битый ответ: сетевой сбой того же рода
                last = e
                if attempt < ATTEMPTS:
                    self._sleep(RETRY_PAUSE_S)
        raise UpdateError(f"сеть недоступна ({host}): {last}")


def _http_error(e: urllib.error.HTTPError, host: str) -> str:
    hdrs = getattr(e, "headers", None)
    remaining = str(hdrs.get("x-ratelimit-remaining", "") if hdrs else "").strip()
    reset = str(hdrs.get("x-ratelimit-reset", "") if hdrs else "").strip()
    if e.code in (403, 429) and remaining == "0" and reset.isdigit():
        when = datetime.fromtimestamp(int(reset), timezone.utc).isoformat(timespec="seconds")
        return f"лимит запросов к GitHub исчерпан — сброс в {when}"
    return f"GitHub HTTP {e.code} ({host}): {e.reason}"


__all__ = ["ATTEMPTS", "BODY_S", "GitHub", "Net", "Reply", "TIMEOUT_S"]
