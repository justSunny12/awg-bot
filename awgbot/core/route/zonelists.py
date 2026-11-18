"""zonelists.py — списки доменов резолвера гостевой зоны: запись файла и ожидание факта
перезапуска (`Paths.dns_reload == "watch"`).

Гость только кладёт файл: перезапуск резолвера зоны делает сам systemd по изменению
файла (юнит наблюдения за путём и разовый юнит перезапуска — скрипт зоны), к systemd
гость не обращается. Резолвер (root) файл гостя не читает: разовый юнит проверяет его
той же формой строк и кладёт проверенную копию в каталог состояния зоны, куда гость не
пишет. Перезапуск поэтому идёт после записи, а не внутри неё; вызывающие опираются на
то, что он уже прошёл (досев набора спрашивает резолвер о новых доменах), — и запись
ждёт его факта: разовый юнит после удачного перезапуска кладёт в каталог состояния
копию списков, с которыми резолвер поднят (отметка). Новая отметка (событие в каталоге
после записи) совпала с записанным — перезапуск прошёл. Не дождались за `APPLY_WAIT_S`
— отказ `failed{why: restart}`, как у отказа перезапуска на хосте; записанный файл
остаётся.

Перезапуск при неизменном содержимом уронил бы кэш имён всем пользователям зоны.
«Не изменилось» — только когда текст совпал и с файлом гостя, и с отметкой (резолвер
поднят ровно с ним): файл на месте ещё не значит, что резолвер его применил. Тогда
файл переписывается заново (новый файл — новое событие для наблюдения), но не в цикле:
отметка может не совпадать и постоянно (её запись после перезапуска отказывает) — тот
же текст, не применённый после записи, переписывается заново не чаще раза в
`REWRITE_AGAIN_S`; между попытками — прежний отказ без записи и без перезапуска.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from typing import Callable, Final

from awgbot.core.os.host import Host, read_failed, tail, write_failed
from awgbot.core.os.watch import Watch
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.core")

APPLY_WAIT_S: Final = 30.0               # срок перезапуска резолвера зоны
TEST_S: Final = 30.0                     # проверка файла резолвером
REWRITE_AGAIN_S: Final = 10 * 60.0       # тот же текст, не применённый резолвером, переписывается заново не чаще
READ_MAX: Final = 16 << 20
# Второй рубеж после сборщика текста: в файл резолвера идут только строки «домен → наборы»
# и комментарии. Любая другая строка — директива резолвера (свой сервер имён, подмена
# адреса, файл журнала), а он работает от root.
_LINE_OK: Final = re.compile(r"(#[^\r\n]*|nftset=/[a-z0-9.-]+/[0-9a-z_#,]+)?")


class ZoneApply:
    def __init__(self, host: Host, *, conf: str, applied: str, scale: float = 1.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """`conf` — файл списков гостя, `applied` — отметка перезапуска резолвера зоны;
        `scale` — множитель сроков процесса (срок ожидания отметки)."""
        self._host: Final = host
        self._conf: Final = conf
        self._applied: Final = applied
        self._scale: Final = scale
        self._clock: Final = clock
        self._guard: Final = threading.Lock()
        # последняя запись, которую резолвер не применил: отпечаток текста, когда, отказ. Перезапуск
        # процесса её забывает — первая сверка пишет заново
        self._again: tuple[str, float, ApiError] | None = None

    def apply(self, text: str) -> None:
        """Файл списков к `text` и факт перезапуска резолвера зоны. Отказ — `ApiError`."""
        if any(_LINE_OK.fullmatch(line) is None for line in text.split("\n")):
            raise ApiError("invalid", {"path": "lists", "why": "shape"})
        same = self._read(self._conf) == text
        if same and self._read(self._applied, quiet=True) == text:
            self._forget()
            return
        if same:
            held = self._held(text)
            if held is not None:
                raise held.copy()                    # тот же текст не применён только что: резолвер не трогается
        folder, name = self._conf.rsplit("/", 1)
        staged = f"{folder}/.{name}.staged"
        self._stage(staged, text)
        mark_dir, mark_name = self._applied.rsplit("/", 1)
        with Watch(mark_dir, (mark_name,)) as watch:
            try:
                # проверенный текст — на место подменой файла: наблюдение видит одно событие
                self._host.write(self._conf, text.encode("utf-8"), mode=self._host.mode(self._conf) or 0o644)
            except OSError as e:
                raise write_failed(self._conf, e) from None
            finally:
                self._drop(staged)
            if self._confirmed(watch, text):
                self._forget()
                return
        refusal = ApiError("failed", {"why": "restart", "program": "dnsmasq"})
        self._failed(text, refusal)
        raise refusal

    # ── шаги ─────────────────────────────────────────────────────────────────
    def _stage(self, path: str, text: str) -> None:
        """Временный файл рядом с конфигом, проверенный резолвером сам по себе: на место он
        встаёт одной подменой имени — без полуфайла. Не прошёл проверку — убран, отказ."""
        try:
            self._host.write(path, text.encode("utf-8"), mode=self._host.mode(self._conf) or 0o644)
        except OSError as e:
            raise write_failed(self._conf, e) from None
        try:
            done = self._host.run(["dnsmasq", "--test", "--conf-file=" + path], timeout=TEST_S, ok=range(256))
            if done.code != 0:
                raise ApiError("failed", {"why": "test", "program": "dnsmasq", "code": done.code,
                                          "detail": tail(done.err or done.out)})
        except ApiError:
            self._drop(path)
            raise

    def _confirmed(self, watch: Watch, text: str) -> bool:
        """Ждать новую отметку, совпавшую с записанным текстом. Каталога отметки нет — её
        некому положить (юнит перезапуска зоны пишет только туда): ждать нечего."""
        if not self._host.exists(self._applied.rsplit("/", 1)[0]):
            log.warning("каталога отметки перезапуска резолвера зоны нет — перезапуск не подтвердить")
            return False
        deadline = self._clock() + APPLY_WAIT_S * self._scale
        while True:
            left = deadline - self._clock()
            if left <= 0 or not watch.wait(left):
                return False
            if self._read(self._applied, quiet=True) == text:
                return True

    def _read(self, path: str, *, quiet: bool = False) -> str | None:
        try:
            return self._host.read(path, limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except (OSError, ApiError) as e:
            if quiet:
                return None                          # отметку не прочесть — применённым не считается ничего
            if isinstance(e, OSError):
                raise read_failed(path, e) from None
            raise

    def _drop(self, path: str) -> None:
        try:
            self._host.remove(path)
        except OSError as e:
            log.warning("временный конфиг списков резолвера зоны не убран: %s", e)

    # ── память о неприменённой записи ────────────────────────────────────────
    def _held(self, text: str) -> ApiError | None:
        with self._guard:
            if self._again is not None and self._again[0] == _print(text) \
                    and self._clock() - self._again[1] < REWRITE_AGAIN_S:
                return self._again[2]
            return None

    def _failed(self, text: str, refusal: ApiError) -> None:
        with self._guard:
            self._again = (_print(text), self._clock(), refusal)
        log.warning("списки резолвера зоны не применены — тот же текст перепишу не раньше чем через %d мин",
                    int(REWRITE_AGAIN_S // 60))

    def _forget(self) -> None:
        with self._guard:
            self._again = None


def _print(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


__all__ = ["APPLY_WAIT_S", "REWRITE_AGAIN_S", "ZoneApply"]
