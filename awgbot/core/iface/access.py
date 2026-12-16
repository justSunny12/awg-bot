"""access.py — конфиги интерфейсов и модели интерфейсов сервера глазами операций модуля.

Конфиг интерфейса — файл `<каталог AWG>/<интерфейс>.conf`. Его закрытый ключ за пределы
службы хоста не выходит: наружу — открытый, выведенный из него; программам он идёт вводом,
а не файлом и не аргументом; вывод программы в отказе — без ключей.

Два вида интерфейсов. Интерфейс сервера — тот, чью модель (`store.py`) держит служба хоста
сервера; заводит её первая операция агента, назвавшая имя (шапка договора), а не сам конфиг
в каталоге: операции читают и правят модель, файл собирается из неё целиком.
У прочих — линков, аплинка шлюза (у службы хоста шлюза моделей нет вовсе), клонов зоны — через
`iface` только чтения и перезапуск: пиры линков правят скрипты `link`, а операций правки пиров
у службы хоста шлюза нет.

Секция `[Interface]` файла интерфейса сервера — истина, модель ведёт перечень пиров: файл
кладут мимо службы хоста (восстановление копии, возврат по снимку данных, перенос на новый
хост — со старым ключом и портом), и ключ модели, вписанный поверх при первой же записи,
отрезал бы всех пользователей. Поэтому каждое чтение модели сверяет с ней секцию файла
(закрытый ключ, строки `Address`, порт, MTU, параметры протокола): разошлась — значения
файла переносятся в модель, файл не переписывается. Перенос — под замком интерфейса:
своя запись (модель, затем файл) посреди него выглядела бы такой же разницей. Замок занят
чужой правкой — чтение отвечает моделью как есть, перенос сделает следующее. Секция без
ключа или первой `Address` по форме в модель не переносится (модель держит последнюю
годную; файл пересоберёт ближайшая запись).

Приём модели из файла, которому есть что выбросить, кладёт принятый файл рядом с моделями (`prev.Prev`) — раз на
приём, до записи модели: не сохранился — модели нет, приём повторится. Что модель из него не взяла (имена ключей
`[Interface]` и `[Peer]`, число строк-комментариев и пиров не по правилу, `left.left_of`), называет строка журнала
без значений и запись приёма, которую отдаёт `conf_wait`. Не выброшено ничего — прежние файл и запись не трогаются.
"""
from __future__ import annotations

import dataclasses
import logging
import threading
import time
from typing import Callable, Final

from awgbot.common import timeouts
from awgbot.core.iface import store
from awgbot.core.iface._res import LINK_NAME
from awgbot.core.iface.left import left_of
from awgbot.core.iface.model import Left
from awgbot.core.iface.revs import Revs
from awgbot.core.iface.strip import strip_quick
from awgbot.core.os.gate import Gate
from awgbot.core.os.halt import Halt
from awgbot.core.os.host import Done, Host, exit_failed, read_failed, write_failed
from awgbot.proto.errors import ApiError, invalid

log = logging.getLogger("awgbot.core")

# программе — меньше, чем классу операции: отказ программы должен успеть уйти ответом
READ_S: Final = timeouts.LOCAL_READ - 1.0
# правка пира в худшем случае — два запуска `syncconf`: приведение ядра и то же при откате; вместе они
# обязаны быть заметно короче класса «применение», иначе отказ не успеет уйти ответом
SYNC_S: Final = timeouts.LOCAL_APPLY / 5
LOCK_WAIT_S: Final = 15.0                # правка пира ждёт замок интерфейса столько (в масштабе сроков): ей самой —
                                         # до 25 с (с откатом)
_ANY: Final = frozenset(range(256))      # код возврата разбираем сами: вывод программы — с ключом


class Confs:
    def __init__(self, host: Host, awg_dir: str, models: store.Store | None, *, watch_dir: str | None = None,
                 clock: Callable[[], float] = time.monotonic, scale: float = 1.0, halt: Halt | None = None) -> None:
        """`models` — модели интерфейсов сервера; `None` — шлюз: всё файлом.
        `watch_dir` — настоящий путь каталога конфигов для наблюдения (под корнем хоста; не
        назван — путь хоста). `scale` — множитель своих ожиданий; `halt` — начало остановки
        службы хоста (обрывает `conf_wait`)."""
        self.host: Final = host
        self.dir: Final = awg_dir.rstrip("/")
        self.models: Final = models
        self.scale: Final = scale
        self.revs: Final = Revs(self.raw, (watch_dir or self.dir).rstrip("/") or "/", clock=clock, scale=scale,
                                halt=halt)
        self._locks: dict[str, Gate] = {}
        self._guard: Final = threading.Lock()
        self._accept: Final = threading.Lock()   # приём модели из файла — один за раз: два приёма не перепишут друг друга
        self._unformed: set[str] = set()         # интерфейсы, о модели не по форме которых журнал уже сказал

    # ── файл ────────────────────────────────────────────────────────────────
    def path(self, iface: str) -> str:
        return f"{self.dir}/{iface}.conf"

    def raw(self, iface: str) -> bytes | None:
        """Конфиг байтами; нет — `None`; не прочитан — `failed{why: read, path}`."""
        path = self.path(iface)
        try:
            return self.host.read(path)
        except (FileNotFoundError, IsADirectoryError):
            return None
        except OSError as e:
            raise read_failed(path, e) from None

    def text(self, iface: str, stage: str = "") -> str:
        """Конфиг текстом (`stage` — суффикс рядом: `.next`); нет — `invalid{why: unknown}`."""
        path = self.path(iface) + stage
        try:
            return self.host.read(path).decode("utf-8", "surrogateescape")
        except (FileNotFoundError, IsADirectoryError):
            raise invalid("iface", "unknown") from None
        except OSError as e:
            raise read_failed(path, e) from None

    def write(self, iface: str, old: bytes | None, new: str) -> None:
        """Своя запись конфига: прежний текст — рядом (`.bak`), новый — подменой; для
        `conf_wait` — своя."""
        path = self.path(iface)
        with self.revs.own(iface):
            try:
                if old is not None:
                    self.host.write(path + ".bak", old, mode=0o600)
                self.host.write(path, new.encode("utf-8", "surrogateescape"), mode=0o600)
            except OSError as e:
                raise write_failed(path, e) from None

    def put_back(self, iface: str, old: bytes | None) -> None:
        """Прежний файл — на место (откат своей записи); его не было — убрать новый."""
        with self.revs.own(iface):
            try:
                if old is None:
                    self.host.remove(self.path(iface))
                else:
                    self.host.write(self.path(iface), old, mode=0o600)
            except OSError as e:
                log.error("интерфейс %s: прежний конфиг не вернулся (%s)", iface, e.strerror)

    # ── модель ──────────────────────────────────────────────────────────────
    def modelled(self, iface: str) -> bool:
        """Имя, которое может получить модель: служба хоста сервера (не шлюз) и не имя линка.
        Есть ли она у имени — `held`."""
        return self.models is not None and LINK_NAME.fullmatch(iface) is None

    def held(self, iface: str) -> store.Model | None:
        """Модель, которая уже есть, — с секцией `[Interface]` файла, если та разошлась с ней
        (шапка); модели нет (или она не по форме этого выпуска), не интерфейс сервера — `None`.
        Модели не заводит: конфиг без модели служба хоста не трогает — это может быть туннель
        администратора хоста, а своими интерфейсы называет агент."""
        if self.models is None or not self.modelled(iface):
            return None
        got = self._stored(iface)
        return None if got is None else self._follow(iface, got)

    def model(self, iface: str) -> store.Model | None:
        """Модель интерфейса сервера для операции агента, назвавшей имя: есть — `held`; нет (или
        она не по форме этого выпуска), а конфиг есть — принимается из файла; не принять —
        `failed{why: read, path}` (файл не трогается, приём — на следующей операции). Не
        интерфейс сервера (линк, шлюз, зона) или ни модели, ни конфига — `None`."""
        got = self.held(iface)
        if got is not None or self.models is None or not self.modelled(iface):
            return got
        with self._accept:
            got = self._stored(iface)
            if got is not None:
                return got
            raw = self.raw(iface)
            if raw is None:
                return None
            text = raw.decode("utf-8", "surrogateescape")
            got, rejected = store.of_text(text)
            if got is None:
                raise read_failed(self.path(iface), OSError(22, "conf"))
            lost = left_of(text, got, rejected)
            # прежний файл — до модели: модель без него означала бы, что строки, которые уйдут из файла первой
            # же записью, нигде не сохранены. Не выброшено ничего (принят собранный файл) — прежний файл и запись
            # приёма остаются от того приёма, которому было что выбросить
            kept = self.models.prev.keep(iface, raw, lost) if lost else None
            if kept is None:
                self.models.prev.unstage(iface)
            if rejected:
                log.warning("интерфейс %s: пиров не по правилу при приёме модели из файла — %d, в модель не взяты",
                            iface, rejected)
            self.models.save(iface, got)
            log.info("интерфейс %s: модель принята из конфига (пиров %d)", iface, len(got.peers))
            if kept is not None:
                self.models.prev.hold(iface, kept)
                log.warning("интерфейс %s: строки конфига вне модели в неё не взяты и уйдут из файла при его сборке "
                            "— ключи [Interface]: %s, ключи [Peer]: %s, строк-комментариев: %d, пиров не по правилу: "
                            "%d; прежний файл — %s", iface, ", ".join(kept.keys) or "нет",
                            ", ".join(kept.peer_keys) or "нет", kept.comments, kept.peers, kept.path)
            return got

    def left(self, iface: str) -> Left | None:
        """Что не взял последний приём модели интерфейса сервера из файла (`prev.Prev.left`); у шлюза — `None`."""
        if self.models is None or not self.modelled(iface):
            return None
        prev = self.models.prev
        if not prev.loaded(iface):
            # первое чтение в процессе: модель по форме, а файлы приёма под временными именами — обрыв между записью
            # модели и переносом; под замком приёма — иначе перенос взял бы временные идущего приёма до его `hold`
            with self._accept:
                if not prev.loaded(iface) and self._stored(iface) is not None:
                    prev.settle(iface)
        return prev.left(iface)

    def _stored(self, iface: str) -> store.Model | None:
        """Модель с диска; не по форме этого выпуска — как её нет. Держаться её было бы некуда:
        все правки интерфейса идут через модель, и после отката между выпусками или оборванной
        записи интерфейс встал бы без правок насовсем. Конфиг собран из модели целиком, с пирами,
        — приём из него возвращает её же; строка журнала — раз на интерфейс."""
        assert self.models is not None
        try:
            return self.models.peek(iface)
        except store.Unformed:
            # без замка: `lock` зовёт сюда (через `known`) под `_guard`; гонка даст разве что вторую строку
            if iface not in self._unformed:
                self._unformed.add(iface)
                log.warning("интерфейс %s: модель в каталоге состояния не по форме этого выпуска — "
                            "принимается из конфига, как при её отсутствии", iface)
            return None

    def _follow(self, iface: str, model: store.Model) -> store.Model:
        """Секция `[Interface]` файла — в модель, если разошлась с ней (шапка)."""
        assert self.models is not None
        found = self._head_of_file(iface)
        if found is None or store.same_head(found, model):
            return model
        with self.lock(iface).idle() as free:
            if not free:
                return model                          # идёт правка интерфейса: перенос — на следующем чтении
            model = self.models.load(iface) or model
            found = self._head_of_file(iface)
            if found is None or store.same_head(found, model):
                return model
            moved = store.with_head(model, found)
            self.models.save(iface, moved)
            log.warning("интерфейс %s: секция [Interface] конфига правлена мимо службы хоста — модель приняла "
                        "её значения (%s)", iface, ", ".join(store.head_diff(model, found)))
            return moved

    def _head_of_file(self, iface: str) -> store.Model | None:
        """Секция `[Interface]` файла как модель (пиры не в счёт); файла нет или секция не
        годится в модель — `None`."""
        raw = self.raw(iface)
        if raw is None:
            return None
        return store.of_text(raw.decode("utf-8", "surrogateescape"))[0]

    def known(self, iface: str) -> bool:
        """Интерфейс есть: конфиг на диске или модель интерфейса сервера."""
        if self.host.exists(self.path(iface)):
            return True
        return self.models is not None and self.modelled(iface) and self._stored(iface) is not None

    def lock(self, iface: str) -> Gate:
        """Замок интерфейса. Заводится только для интерфейса, который есть (конфиг или модель):
        иначе команды с выдуманными именами копили бы замки без предела."""
        with self._guard:
            held = self._locks.get(iface)
            if held is None:
                if not self.known(iface):
                    raise invalid("iface", "unknown")
                # повторный вход того же потока: правка, держащая замок, читает модель, а чтение
                # модели само берёт замок на перенос секции файла
                held = self._locks[iface] = Gate("iface", LOCK_WAIT_S * self.scale, again=True)
            return held

    # ── ядро ────────────────────────────────────────────────────────────────
    def sync(self, iface: str) -> None:
        """Ядро — к конфигу, без перезапуска интерфейса. Срезанный конфиг (с закрытым
        ключом) идёт программе вводом, диска не касается."""
        bare = strip_quick(self.text(iface))
        self.secret(["awg", "syncconf", iface, "/dev/stdin"], SYNC_S, bare.encode("utf-8", "surrogateescape"))

    def kernel_peers(self, iface: str) -> frozenset[str] | None:
        """Ключи пиров интерфейса в ядре; интерфейс не поднят — `None`."""
        done = self.host.run(["awg", "show", iface, "peers"], timeout=READ_S, ok=_ANY)
        return None if done.code != 0 else frozenset(done.out.split())

    def settle(self, iface: str, pub: str, *, want: bool) -> None:
        """Путь «без изменений»: файл уже такой, но прошлую правку мог оборвать
        перезапуск службы хоста между записью файла и `syncconf` — тогда пир в ядре
        остался (отозванное устройство с доступом) или не появился, а повтор
        ответил бы «не было» / «уже есть». Ядро расходится с файлом по этому
        пиру — привести (отказ — отказ операции: повтор обязан сойтись)."""
        have = self.kernel_peers(iface)
        if have is None:
            return                                           # интерфейс не поднят: сверять не с чем
        if (pub in have) != want:
            log.warning("интерфейс %s: пир в ядре расходится с конфигом (оборванная правка) — привожу", iface)
            self.sync(iface)

    def secret(self, argv: list[str], timeout: float, stdin: bytes | None = None) -> Done:
        """Запуск программы, которая работает с ключами: в отказ идёт только её
        вывод ошибок, и тот — без ключей (строку, которую программа не разобрала и
        напечатала, она могла взять из конфига). Ключи вычищаются из вывода целиком,
        до обрезки хвоста."""
        try:
            done = self.host.run(argv, timeout=timeout, stdin=stdin, ok=_ANY)
        except ApiError as e:
            if e.data.get("why") != "timeout":
                raise
            # хвост собрал сам хост (программа не уложилась в срок): в нём может быть её обычный вывод, и
            # обрезан он где придётся — хоть посреди ключа, а кусок ключа уже не узнать. Отказ — без хвоста
            raise ApiError(e.name, {k: v for k, v in e.data.items() if k != "detail"}) from None
        if done.code != 0:
            raise exit_failed(argv[0], dataclasses.replace(done, out=""))    # обычный вывод в отказ не идёт
        return done


__all__ = ["READ_S", "SYNC_S", "LOCK_WAIT_S", "Confs"]
