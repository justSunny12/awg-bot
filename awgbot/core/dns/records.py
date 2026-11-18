"""records.py — файл записей резолвера администратора: сервисы SMB локальных
сетей шлюзов для устройств администратора в туннеле (DNS-SD, RFC 6763).

Приходят записи (имя сервиса, метка хоста, адрес, порт) и подсети, по обратным
зонам которых устройство ищет домены обзора (`b._dns-sd._udp.<зона>`); служба хоста
проверяет их форму, собирает текст здесь же, пишет файл в каталог записей
экземпляра, проверяет конфиг экземпляра резолвером (`dnsmasq --test`) и
перезапускает его — один рестарт на все записи; перед рестартом юниты перечитываются, а
юнит экземпляра включается (выключенный руками после записи снова стартует с системой).
Не принят или не поднялся — прежний файл возвращён (и ещё один рестарт на нём), `failed`.
Те же записи — файл не трогается: рестарт уронил бы кэш имён. Записей нет — файл
снимается. Домен обзора `awg.internal` зарезервирован ICANN и апстримом не уходит.

Замок постановки — один на резолвер администратора: его же берёт установка экземпляра
(`dns.admin_ensure`, `setup.py`). Скрипт установки проверяет конфиг экземпляра вместе с
каталогом записей и перезапускает экземпляр; постановка записей посреди его хода увидела бы
половину чужой правки (или её откат), и два рестарта пошли бы вперемешку.

Постановка ведёт отметку хода (`dns-records.pending` в каталоге состояния службы
хоста): ставится до записи файла, снимается после рестарта. Файл уже такой, а
отметка стоит — прежнюю постановку оборвали между файлом и рестартом (экземпляр
этих записей не читал): рестарт без записи. Отметки нет — файл прочитан
экземпляром (его положила прежняя жизнь или уже законченная постановка): ничего.
Экземпляра резолвера администратора на хосте нет — `unavailable{why: admin_dns}`.
Такт возвращает файл, если его правили руками или сняли, — пока экземпляр
стоит.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Final, Mapping, Sequence

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.dns._res import ADMIN_CONF, ADMIN_UNIT, RECORDS, RECORDS_DIR
from awgbot.core.dns.model import BROWSE_DOMAIN, SmbService, shaped, zones_of
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done, Host, read_failed, tail
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Net4

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "dns.records"
OWNER: Final = "# awg-bot (сервер AWG): SMB локальных сетей шлюзов для устройств админа."
READ_MAX: Final = 1 << 20
# самый длинный путь — ожидание замка, проверка, перечитка юнитов, включение, рестарт, is-active, возврат
# прежнего и снова то же — строго меньше класса «скрипт»: 20 + 20 + 2 × (5 + 5 + 18 + 5) = 106 с
WAIT_S: Final = 20.0                                # постановка ждёт замок резолвера администратора столько
TEST_S: Final = timeouts.LOCAL_SCRIPT / 6           # проверка конфига резолвером
RESTART_S: Final = 18.0                             # рестарт экземпляра
RELOAD_S: Final = 5.0                               # `daemon-reload`
ENABLE_S: Final = 5.0                               # `enable` — без перезапуска
ACTIVE_S: Final = 5.0                               # `is-active` — мгновенный вопрос

_D: Final = BROWSE_DOMAIN.replace(".", r"\.")
# Построчный белый список файла записей — те же шаблоны, что у помощника записей соседей на
# шлюзе: последний рубеж против server=/address=/conf-file= в конфиге резолвера, который
# работает от root.
LINE_RES: Final = tuple(re.compile(p) for p in (
    r"^#.*$",
    r"^local=/" + _D + r"/$",
    r"^ptr-record=l?b\._dns-sd\._udp\.([0-9]{1,3}\.){4}in-addr\.arpa," + _D + r"$",
    r"^ptr-record=l?b\._dns-sd\._udp\." + _D + r"," + _D + r"$",
    r"^ptr-record=_services\._dns-sd\._udp\." + _D + r",_smb\._tcp\." + _D + r"$",
    r'^ptr-record=_smb\._tcp\.' + _D + r',"[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'"$',
    r'^srv-host="[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'",[A-Za-z0-9-]{1,63}\.' + _D + r',[0-9]{1,5}$',
    r'^txt-record="[A-Za-z0-9 _-]{1,63}\._smb\._tcp\.' + _D + r'",""$',
    r"^host-record=[A-Za-z0-9-]{1,63}\." + _D + r",[0-9]{1,3}(\.[0-9]{1,3}){3}$",
))


def lines_ok(text: str) -> bool:
    """Каждая непустая строка файла записей совпадает с одним из `LINE_RES`."""
    for line in (text or "").splitlines():
        if line and not any(p.fullmatch(line) for p in LINE_RES):
            return False
    return True


def render_records(items: Sequence[Mapping[str, object]], zones: Sequence[str], owner: str, digest: str) -> str:
    """Файл записей. `items` — записи `{"n": имя, "h": метка хоста, "a": адрес, "p": порт}` по
    форме, в нужном порядке; пусто — пустая строка (файл снимается, а не пишется пустым).
    `owner` — первая строка (комментарий), `digest` — отпечаток источника во второй. Метки
    хостов и имена инстансов делаются уникальными: совпавшие у двух записей (`naspi5`,
    `naspi5-2`; «NAS», «NAS 2» — регистр не в счёт, dnsmasq приводит к нижнему) иначе слились
    бы в один сервер с двумя целями SRV."""
    if not items:
        return ""
    d = BROWSE_DOMAIN
    lines = [owner, f"# hash={digest}", f"local=/{d}/"]
    for z in zones:
        lines.append(f"ptr-record=b._dns-sd._udp.{z},{d}")
        lines.append(f"ptr-record=lb._dns-sd._udp.{z},{d}")
    lines.append(f"ptr-record=b._dns-sd._udp.{d},{d}")
    lines.append(f"ptr-record=lb._dns-sd._udp.{d},{d}")
    lines.append(f"ptr-record=_services._dns-sd._udp.{d},_smb._tcp.{d}")
    used: set[str] = set()
    used_names: set[str] = set()
    for r in items:
        base = str(r["h"])
        host, k = base, 1
        while host in used:
            k += 1
            host = f"{base[:60]}-{k}"
        used.add(host)
        name, k = str(r["n"]), 1
        while name.lower() in used_names:
            k += 1
            name = f"{str(r['n'])[:60]} {k}"
        used_names.add(name.lower())
        inst = f'"{name}._smb._tcp.{d}"'
        lines.append(f"ptr-record=_smb._tcp.{d},{inst}")
        lines.append(f"srv-host={inst},{host}.{d},{r['p']}")
        lines.append(f'txt-record={inst},""')
        lines.append(f"host-record={host}.{d},{r['a']}")
    return "\n".join(lines) + "\n"


def body_of(services: tuple[SmbService, ...], nets: tuple[Net4, ...], digest: str) -> dict[str, Any]:
    """Образ: записи по форме и в порядке (адрес, порт), подсети, отпечаток.
    Запись не по форме или два сервиса на один адрес и порт — `invalid`."""
    items = []
    seen: set[tuple[str, int]] = set()
    for s in services:
        if not shaped(s.name, s.host, str(s.addr), int(s.port)):
            raise invalid("services", "shape")
        if (str(s.addr), int(s.port)) in seen:
            raise invalid("services", "duplicate")
        seen.add((str(s.addr), int(s.port)))
        items.append({"n": s.name, "h": s.host, "a": str(s.addr), "p": int(s.port)})
    if any(ch not in "0123456789abcdef" for ch in digest):
        raise invalid("digest", "shape")
    return {"items": sorted(items, key=lambda r: (r["a"], r["p"])), "nets": [str(n) for n in nets], "digest": digest}


def render(body: Any) -> str:
    """Текст файла по образу; образ не по форме — `ValueError`/`TypeError`."""
    items: list[dict[str, object]] = []
    for r in body["items"]:
        name, host, addr, port = str(r["n"]), str(r["h"]), str(r["a"]), int(r["p"])
        if not shaped(name, host, addr, port):
            raise ValueError("запись")
        items.append({"n": name, "h": host, "a": addr, "p": port})
    return render_records(items, zones_of(str(n) for n in body["nets"]), OWNER, str(body["digest"]))


class Records:
    def __init__(self, host: Host, desired: Desired, *, mark: str | None, lock: Gate, scale: float = 1.0,
                 conf: str = ADMIN_CONF, records: str = RECORDS, unit: str = ADMIN_UNIT) -> None:
        """`mark` — путь хоста отметки хода постановки (`None` — без отметки); `lock` — замок
        резолвера администратора, общий с его установкой; `scale` — множитель ожидания замка."""
        self._host: Final = host
        self._desired: Final = desired
        self._conf: Final = conf
        self._records: Final = records
        self._unit: Final = unit
        self._mark: Final = mark
        self._lock: Final = lock
        self._wait: Final = WAIT_S * scale

    # ── команда ──────────────────────────────────────────────────────────────
    def put(self, services: tuple[SmbService, ...], nets: tuple[Net4, ...], digest: str) -> bool:
        body = body_of(services, nets, digest)
        text = render(body)
        with self._lock.within(self._wait):
            if not self._host.exists(self._conf):
                raise ApiError("unavailable", {"why": "admin_dns"})
            held = self._desired.get(RESOURCE)
            if held is not None and held.body == body:
                self._apply(text)                    # файл могли править — приводится; тот же — не трогается
                return False
            self._desired.put(RESOURCE, body, (held.gen if held is not None else 0) + 1,
                              lambda _held: self._apply(text))
            return True

    # ── такт ─────────────────────────────────────────────────────────────────
    def check(self) -> None:
        """Файл записей разошёлся с принятым (правили руками, сняли) — вернуть;
        экземпляра резолвера администратора нет — ничего. Замок занят командой —
        такт пропускает круг."""
        with self._lock.idle() as free:
            if not free:
                return
            held = self._desired.get(RESOURCE)
            if held is None or not self._host.exists(self._conf):
                return
            try:
                text = render(held.body)
            except (ValueError, TypeError, KeyError):
                log.error("принятые записи резолвера администратора не по форме — файл не трогаю")
                return
            differs = (self._read() or "") != text
            if differs:
                log.warning("файл записей резолвера администратора разошёлся с принятым — возвращаю")
            if differs or self._marked():                   # отметка при совпавшем файле — доводим оборванное
                try:
                    self._apply(text)
                except ApiError as e:
                    log.warning("файл записей резолвера администратора не возвращён: %s %r", e.name, e.data)

    # ── хост ─────────────────────────────────────────────────────────────────
    def _read(self) -> str | None:
        try:
            return self._host.read(self._records, limit=READ_MAX).decode("utf-8", "replace")
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(self._records, e) from None

    def _apply(self, text: str) -> None:
        """Файл к `text` и рестарт экземпляра. Файл уже такой — ничего; но стоит
        отметка оборванной постановки — один рестарт (отказ — `failed`: отметка
        остаётся, образ не принят, команда повторится)."""
        if text and not lines_ok(text):
            raise invalid("services", "shape")       # второй рубеж: строка вне белого списка в конфиг не идёт
        old = self._read()
        if (old or "") == text:
            if self._marked():
                self._restart()
                self._unmark()
                log.info("записи резолвера администратора: оборванная постановка доведена — экземпляр перезапущен")
            return
        self._set_mark()                                     # до файла: упади процесс после — повтор перезапустит
        if text:
            self._host.mkdir(RECORDS_DIR if self._records == RECORDS else self._records.rsplit("/", 1)[0], mode=0o755)
            self._host.write(self._records, text.encode("utf-8"), mode=0o644)
        else:
            self._host.remove(self._records)
        try:
            done = self._host.run(["dnsmasq", "--test", "--conf-file=" + self._conf], timeout=TEST_S, ok=range(256))
            if done.code != 0:
                raise _failed("test", "dnsmasq", done)
        except ApiError:
            if self._back(old):
                self._unmark()                       # прежний файл на месте, экземпляр нового не читал
            raise
        try:
            self._restart()
        except ApiError:
            back = self._back(old)
            try:
                self._restart()
                if back:
                    self._unmark()                   # экземпляр — на прежнем файле; иначе отметка ждёт повтора
            except ApiError as e:
                log.error("резолвер администратора на прежних записях не перезапущен: %s %r", e.name, e.data)
            raise
        self._unmark()
        log.info("записи резолвера администратора: %s", "обновлены" if text else "сняты")

    def _marked(self) -> bool:
        return self._mark is not None and self._host.exists(self._mark)

    def _set_mark(self) -> None:
        if self._mark is not None:
            self._host.write(self._mark, b"1\n", mode=0o600)

    def _unmark(self) -> None:
        if self._mark is not None:
            self._host.remove(self._mark)

    def _restart(self) -> None:
        # юниты перечитываются, экземпляр включается: его юнит могли переписать или выключить руками;
        # отказ этих двух шагов рестарт не держит — решает, поднялся ли экземпляр
        self._host.run(["systemctl", "daemon-reload"], timeout=RELOAD_S, ok=range(256))
        self._host.run(["systemctl", "enable", self._unit], timeout=ENABLE_S, ok=range(256))
        done = self._host.run(["systemctl", "restart", self._unit], timeout=RESTART_S, ok=range(256))
        if done.code != 0:
            raise _failed("restart", "systemctl", done)
        done = self._host.run(["systemctl", "is-active", "--quiet", self._unit], timeout=ACTIVE_S, ok=range(256))
        if done.code != 0:
            raise ApiError("failed", {"why": "inactive", "program": "systemctl", "code": done.code})

    def _back(self, old: str | None) -> bool:
        try:
            if old is None:
                self._host.remove(self._records)
            else:
                self._host.write(self._records, old.encode("utf-8"), mode=0o644)
            return True
        except (ApiError, OSError) as e:
            log.error("прежний файл записей резолвера администратора не возвращён: %s", e)
            return False


def _failed(why: str, program: str, done: Done) -> ApiError:
    """Программа отказала: `failed{why, program, code, detail}` — `detail` хвостом её вывода."""
    return ApiError("failed", {"why": why, "program": program, "code": done.code, "detail": tail(done.err or done.out)})
