"""feeds.py — внешние списки и конфиг dnsmasq: загрузка, запрос к dnsmasq бота для досева, запись конфига
резолвера зоны гостевым экземпляром (проверка — исполнителем зоны, перезапуск — сам systemd по записи файла)."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import tempfile
import threading
import time
from typing import Optional, Sequence

from awgbot.common import config
from awgbot.infra import rsvzone, zonexec
from awgbot.util import fsatomic, net4

from .base import log, RoutingError

# строка конфига списков: пусто, комментарий или «nftset=/домен/наборы» (набор — «4#семейство#таблица#имя»).
# Та же форма — у разового юнита перезапуска резолвера зоны (`--dns-apply` скрипта зоны): он от root
# проверяет файл гостя заново, прежде чем резолвер его прочтёт; запись там и здесь одна и та же
_LINE_OK = re.compile(r"(#[^\r\n]*|nftset=/[a-z0-9.-]+/[0-9a-z_#,]+)?")
APPLIED_NAME = "dnsmasq-rf.applied"     # отметка перезапуска резолвера зоны — в каталоге состояния зоны

# ─────────────────────────────────────────────────────────────────────────────
# Внешние списки и конфиг dnsmasq
# ─────────────────────────────────────────────────────────────────────────────

def fetch(url: str, timeout: int = 10) -> tuple[Optional[str], str, int]:
    """Скачать текст. Возвращает (тело, ошибка, код ответа).

    Не исключение: недоступность апстрима не должна ронять ни старт бота, ни
    цикл мониторинга. Прежний набор при этом остаётся в силе — застывший список
    всё ещё покрывает большинство сервисов, а пустой не покрывает ни одного.

    Но и не молчаливый None: «не достучались», «файла нет по адресу» и
    «ответили пустым» лечатся в разных местах, а дальше все трое выглядят нулём
    записей. Различить их можно только здесь, поэтому наружу идут и текст
    ошибки, и код: 404 означает переехавший файл, 429 — наш собственный лимит,
    и совет по ним прямо противоположный.

    Код — 0, когда HTTP-ответа не было вовсе (DNS, TLS, таймаут).
    """
    import urllib.error
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "awg-bot"})
        with net4.urlopen(req, timeout=timeout) as resp:              # только IPv4
            return resp.read().decode("utf-8", errors="replace"), "", 200
    except urllib.error.HTTPError as e:
        log.warning("routing: не скачался %s (%s)", url, e)
        return None, (str(e) or e.__class__.__name__)[:200], int(e.code)
    except Exception as e:                                # noqa: BLE001
        log.warning("routing: не скачался %s (%s)", url, e)
        return None, (str(e) or e.__class__.__name__)[:200], 0


def ask_dnsmasq(server: str, domain: str, timeout: float) -> bool:
    """Задать dnsmasq бота A-запрос по домену. True — в ответе есть адреса.

    Досев набора: адреса в набор кладёт сам dnsmasq по своей директиве
    `ipset=/домен/vpn_uN` — она действует на любой ответ, и спросивший бот для
    неё ничем не отличается от устройства (man dnsmasq, --ipset: «Places the
    resolved IP addresses of queries for one or more domains in the specified
    Netfilter IP set»). Бот в набор ничего не пишет, поэтому набор совпадает
    с тем, что dnsmasq отдаёт устройствам.

    Цена лишнего адреса в наборе — «поедет на шлюз»: досев по домену на общем
    хостинге может утащить в канал шлюза чужой адрес. Эффект заперт в наборе
    одного профиля и снимается удалением домена из его списка — ровно как от
    запроса самого устройства.

    Свой DNS-клиент по UDP (dnsapi.common.query), порт 53, потолок — timeout:
    нет ответа, ошибка сервера, искажённый ответ — False, не исключение.
    """
    from awgbot.util.dnsapi import common as dns
    try:
        recs = dns.query(server, domain, 1, timeout)
    except dns.DnsError:
        return False
    return any(rtype == 1 for _name, rtype, *_rest in recs)


def put_domain_lists(lists: Sequence[tuple[str, Sequence[str]]]) -> bool:
    """Списки доменов резолвера — все разом: `[(набор, домены), …]`, общий
    первым. На хосте конфиг резолвера собирает, проверяет и применяет core; у
    гостя — сам процесс, тем же текстом (резолвер зоны перезапускает systemd по
    записи). True — списки изменились (был рестарт резолвера). Домен или имя
    набора не по форме — `RoutingError`: негодное вызывающий отсеивает до вызова."""
    from . import backend
    return backend.get().domains_put(lists)


def write_dnsmasq_conf(text: str, path: str = None) -> bool:
    """Записать конфиг списков — путь гостевого экземпляра (на хосте это делает
    core). True — файл изменился (резолвер зоны перезапущен).

    Гость только кладёт файл: перезапуск резолвера зоны делает сам systemd по
    изменению файла (юнит наблюдения за путём и разовый юнит перезапуска —
    `install/reserve-zone-setup.sh`), к systemd гость не обращается. Резолвер
    (root) файл гостя не читает: разовый юнит проверяет его той же формой строк и
    кладёт проверенную копию в каталог состояния зоны, куда гость не пишет.
    Перезапуск поэтому идёт после записи, а не внутри неё; вызывающие опираются
    на то, что он уже прошёл (досев набора спрашивает резолвер о новых доменах), —
    и запись ждёт его факта: разовый юнит после удачного перезапуска кладёт в
    каталог состояния копию списков, с которыми резолвер поднят (`applied_path`);
    новая копия (не та, что лежала до записи) совпала с записанным — перезапуск
    прошёл. Не дождались за `APPLY_WAIT_S` — отказ, как прежде отказ перезапуска;
    записанный файл остаётся.

    Дифф-скип обязателен: реконсиляция ходит по расписанию, а рестарт dnsmasq
    роняет кэш ВСЕМ пользователям. Перезапускать при неизменном содержимом — значит
    регулярно портить резолвинг на ровном месте. «Не изменилось» — только когда
    текст совпал и с файлом гостя, и с отметкой (резолвер поднят ровно с ним): файл
    на месте ещё не значит, что резолвер его применил — наблюдение не поднялось,
    проверка от root отказала, перезапуск не уложился в срок. Тогда файл
    переписывается заново (новый файл — новое событие для наблюдения) и запись ждёт
    отметку, как обычная; иначе после одного отказа резолвер оставался бы без
    списков до их следующей смены, а сверки отвечали бы «без изменений». Но не в
    цикле: отметка может не совпадать и постоянно (её запись после перезапуска
    отказывает, списки больше предела, который принимает проверка от root) — тогда
    каждая сверка будила бы резолвер и ждала его срок. Тот же текст, не применённый
    после записи, переписывается заново не чаще раза в `REWRITE_AGAIN_S`; между
    попытками — отказ словами прежнего, без записи и без перезапуска резолвера.

    Именно restart, а не reload: SIGHUP перечитывает hosts и чистит кэш, но НЕ
    конфиг-файлы — новые директивы nftset= через reload не подхватываются.
    """
    path = path or config.ROUTING_DNSMASQ_CONF
    # Второй рубеж после сборщика текста: в файл резолвера идут только строки
    # «домен → наборы» и комментарии. Любая другая строка — директива резолвера
    # (свой сервер имён, подмена адреса, файл журнала), а он работает от root.
    bad = next((n for n, line in enumerate(text.split("\n"), 1) if not _LINE_OK.fullmatch(line)), 0)
    if bad:
        raise RoutingError(f"конфиг списков не записан: строка {bad} не по форме")
    same = False
    try:
        with open(path, "r", encoding="utf-8") as f:
            same = f.read() == text
            if same and _mark_text() == text:
                _again_forget(path)
                return False
    except FileNotFoundError:
        pass
    except OSError as e:
        raise RoutingError(f"Не прочитать {path}: {e}")
    if same:
        held = _again_held(path, text)
        if held:
            raise RoutingError(held)                 # тот же текст не применён только что: резолвер не трогается

    # Синтаксис — до того, как файл встанет на место: systemd перезапускает резолвер
    # по самому появлению файла, и битая строка уронила бы DNS всем пользователям до
    # следующего удачного скачивания. Проверяется готовый временный файл рядом — сам
    # по себе; на место он встаёт одной подменой имени (без полуфайла, права прежнего файла)
    tmp = _staged(path, text)
    try:
        try:
            test = zonexec.run(["dnsmasq", "--test", "--conf-file=" + tmp], timeout=30)
        except (OSError, zonexec.Timeout) as e:
            raise RoutingError(f"конфиг списков не проверен (файл возвращён): {e}") from None
        if test.returncode != 0:
            raise RoutingError("dnsmasq отверг конфиг списков (файл возвращён): "
                               + (test.stderr or test.stdout).decode(errors="replace").strip()[-300:])
        before = _mark_id()                       # прежняя отметка не сойдёт за перезапуск по этой записи
        _put_in_place(tmp, path)
        tmp = ""
    finally:
        if tmp:
            _drop(tmp)
    if not _applied(text, before):
        said = f"Не перезапустить dnsmasq: резолвер зоны не подтвердил перезапуск за {APPLY_WAIT_S} с"
        _again_failed(path, text, said)
        raise RoutingError(said)
    _again_forget(path)
    return True


APPLY_WAIT_S = 30          # прежний срок перезапуска резолвера
_APPLY_POLL_S = 0.1
REWRITE_AGAIN_S = 10 * 60  # тот же текст, не применённый резолвером, переписывается заново не чаще
_clock = time.monotonic    # часы повторной записи — имя модуля: тест двигает их сам
# память процесса о последней записи, которую резолвер не применил: файл и отпечаток текста, сколько раз
# подряд, когда, слова отказа; перезапуск процесса её забывает — первая сверка пишет заново
_again: dict = {}
_again_lock = threading.Lock()


def _print(path: str, text: str) -> tuple[str, str]:
    return os.path.abspath(path), hashlib.sha256(text.encode("utf-8")).hexdigest()


def _again_held(path: str, text: str) -> str:
    """Слова прежнего отказа, если тот же текст не применён после записи меньше `REWRITE_AGAIN_S`
    назад; иначе пусто — писать заново."""
    with _again_lock:
        if _again.get("print") == _print(path, text) and _clock() - float(_again.get("at") or 0) < REWRITE_AGAIN_S:
            return str(_again.get("said") or "")
        return ""


def _again_failed(path: str, text: str, said: str) -> None:
    """Запись текста не применена: запомнить, когда и сколько раз подряд."""
    mark = _print(path, text)
    with _again_lock:
        n = int(_again.get("n") or 0) + 1 if _again.get("print") == mark else 1
        _again.clear()
        _again.update({"print": mark, "n": n, "at": _clock(), "said": said})
    log.warning("routing: списки резолвера зоны не применены (%d раз подряд) — тот же текст перепишу не раньше "
                "чем через %d мин", n, REWRITE_AGAIN_S // 60)


def _again_forget(path: str) -> None:
    """Списки этого файла применены: счёт подряд — заново."""
    with _again_lock:
        if (_again.get("print") or ("",))[0] == os.path.abspath(path):
            _again.clear()


def applied_path() -> str:
    """Отметка перезапуска резолвера зоны: копия проверенных списков, с которыми он
    поднят. Её кладёт разовый юнит перезапуска (root) в каталог состояния зоны —
    гостю он только на чтение, и убрать прежнюю отметку гость не может: свежей
    считается только отметка, которой не было до записи (`_mark_id`)."""
    return os.path.join(str(rsvzone.STATE_DIR), APPLIED_NAME)


def _mark_id() -> Optional[tuple[int, int, int]]:
    """Какая отметка лежит сейчас: юнит кладёт её новым файлом и подменой имени,
    поэтому новая отметка — другой файл. Нет отметки — None."""
    try:
        st = os.stat(applied_path())
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_ctime_ns


def _mark_text() -> Optional[str]:
    """Списки, с которыми резолвер зоны поднят сейчас (текст отметки); нет отметки или
    не прочесть — None: применённым не считается ничего."""
    try:
        with open(applied_path(), "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return None


def _staged(path: str, text: str) -> str:
    """Временный файл рядом с конфигом: текст целиком, права прежнего файла (нового — как у open() под маской сервиса)."""
    folder = os.path.dirname(os.path.abspath(path))
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        mode = fsatomic.NEW_FILE_MODE
    except OSError as e:
        raise RoutingError(f"Не записать {path}: {e}") from None
    try:
        fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=folder)
    except OSError as e:
        raise RoutingError(f"Не записать {path}: {e}") from None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
    except OSError as e:
        _drop(tmp)
        raise RoutingError(f"Не записать {path}: {e}") from None
    return tmp


def _put_in_place(tmp: str, path: str) -> None:
    """Проверенный файл — на место одной подменой имени; её и видит systemd."""
    try:
        os.replace(tmp, path)
    except OSError as e:
        raise RoutingError(f"Не записать {path}: {e}") from None
    fsatomic.fsync_dir(os.path.dirname(os.path.abspath(path)))


def _applied(text: str, before: Optional[tuple[int, int, int]]) -> bool:
    """Ждать факта перезапуска: новая отметка (не `before`) совпала с записанным текстом."""
    mark = applied_path()
    deadline = time.monotonic() + APPLY_WAIT_S
    while True:
        try:
            with open(mark, "rb") as f:
                st = os.fstat(f.fileno())
                if (st.st_ino, st.st_mtime_ns, st.st_ctime_ns) != before and f.read().decode("utf-8", "replace") == text:
                    return True
        except OSError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(_APPLY_POLL_S)


def _drop(tmp: str) -> None:
    try:
        os.unlink(tmp)
    except OSError as e:
        log.warning("routing: временный конфиг списков не убран: %s", e)
