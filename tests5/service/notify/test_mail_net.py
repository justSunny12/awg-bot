"""Сеть ящика (`notify/mail/_net.py`): шифрование по порту, коды причин отказа, непрочитанное и в папках «спам».

Цена ошибки: ящик с SMTP на порту 465 (так его дают многие провайдеры) не работает вовсе — сервер ждёт
TLS-рукопожатия, проверка и письма висят до срока; IMAP на порту 143 не работает; неверный пароль назван
«сервер недоступен», и человек ищет не то; письмо с кодом, попавшее под спам-фильтр, не находится.

Подставная сеть — классы соединений IPv4 `common/net4` (их и только их зовёт закрытая часть модуля): тест
видит, какое соединение открыто, с шифрованием ли сразу и был ли STARTTLS.
"""
from __future__ import annotations

import imaplib
import ssl
from email.message import EmailMessage
from typing import Any

import pytest

from awgbot.agent.notify.mail import _net
from awgbot.agent.notify.mail.model import Draft
from awgbot.common import net4


class _Conn:
    """Соединение почты без сети: журнал — (класс, порт, шифрование сразу) и шаги."""

    log: list[tuple[Any, ...]] = []
    fail_login: BaseException | None = None
    folders: dict[str, list[tuple[str, str]]] = {}
    fail_select: dict[str, BaseException] = {}           # папка → сбой её выбора
    fail_fetch: dict[tuple[str, int], BaseException] = {}  # (папка, номер письма) → сбой чтения заголовка
    fail_store: dict[tuple[str, int], BaseException] = {}  # (папка, номер письма) → отметка применена, ответа нет

    def __init__(self, host: str, port: int, **kw: Any) -> None:
        self.log.append((type(self).__name__, port, "context" in kw or "ssl_context" in kw))
        self.selected = ""
        self.seen: list[bytes] = []

    def starttls(self, **kw: Any) -> None:
        self.log.append(("starttls",))

    def login(self, *a: Any) -> None:
        self.log.append(("login",))
        if self.fail_login is not None:
            raise self.fail_login

    def send_message(self, msg: EmailMessage) -> None:
        self.log.append(("send", msg["To"], msg["Subject"]))

    def logout(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def close(self) -> None:
        pass

    def __enter__(self) -> "_Conn":
        return self

    def __exit__(self, *a: Any) -> bool:
        return False

    # IMAP: папки, поиск непрочитанного, заголовки, отметка прочитанного
    def select(self, folder: str) -> tuple[str, list[bytes]]:
        if folder in self.fail_select:
            raise self.fail_select[folder]
        if folder not in self.folders:
            raise imaplib.IMAP4.error(f"no folder {folder}")
        self.selected = folder
        return "OK", [b"1"]

    def search(self, charset: Any, what: str) -> tuple[str, list[bytes]]:
        n = len(self.folders[self.selected])
        return "OK", [b" ".join(str(i).encode() for i in range(1, n + 1))]

    def fetch(self, num: bytes, what: str) -> tuple[str, list[Any]]:
        if (self.selected, int(num)) in self.fail_fetch:
            raise self.fail_fetch[(self.selected, int(num))]
        subject, sender = self.folders[self.selected][int(num) - 1]
        head = f"Subject: {subject}\r\nFrom: Someone <{sender}>\r\n\r\n".encode()
        return "OK", [(b"1 (BODY[HEADER] {%d}" % len(head), head)]

    def store(self, num: bytes, op: str, flag: str) -> tuple[str, list[bytes]]:
        self.log.append(("seen", self.selected, int(num)))
        if (self.selected, int(num)) in self.fail_store:
            raise self.fail_store[(self.selected, int(num))]
        return "OK", []


class SMTP4(_Conn):
    pass


class SMTP_SSL4(_Conn):
    pass


class IMAP44(_Conn):
    pass


class IMAP4_SSL4(_Conn):
    pass


@pytest.fixture
def log(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    _Conn.log = []
    _Conn.fail_login = None
    _Conn.folders = {}
    _Conn.fail_select = {}
    _Conn.fail_fetch = {}
    _Conn.fail_store = {}
    for cls in (SMTP4, SMTP_SSL4, IMAP44, IMAP4_SSL4):
        monkeypatch.setattr(net4, cls.__name__, cls)
    return _Conn.log


def box(smtp_port: int = 587, imap_port: int = 993) -> Draft:
    return Draft(login="box@example.org", password="DUMMY-pass-1234", imap_host="imap.example.org",  # type: ignore[arg-type]
                 imap_port=imap_port, smtp_host="smtp.example.org", smtp_port=smtp_port)  # type: ignore[arg-type]


def _send(b: Draft) -> None:
    _net.Smtp().send(b, "to@example.org", "DUMMY", "DUMMY", [])


def test_smtp_465_is_tls_at_once(log):
    _send(box(smtp_port=465))
    assert log[:2] == [("SMTP_SSL4", 465, True), ("login",)], "SMTP 465 пошёл STARTTLS-ом: сервер ждёт TLS сразу"


@pytest.mark.parametrize("port", [587, 25, 2525])
def test_other_smtp_ports_are_starttls(log, port):
    _send(box(smtp_port=port))
    assert log[:3] == [("SMTP4", port, False), ("starttls",), ("login",)], "SMTP не на 465 — без STARTTLS"
    assert log[3] == ("send", "to@example.org", "DUMMY")


def test_imap_143_is_starttls_and_993_is_tls_at_once(log):
    _net.Smtp().check(box(imap_port=143))
    assert log[:3] == [("IMAP44", 143, False), ("starttls",), ("login",)], "IMAP 143 без STARTTLS"
    log.clear()
    _net.Smtp().check(box(imap_port=993))
    assert log[:2] == [("IMAP4_SSL4", 993, True), ("login",)], "IMAP 993 не TLS сразу"


def test_the_check_logs_in_by_imap_and_then_by_smtp_and_sends_nothing(log):
    _net.Smtp().check(box())
    assert [x[0] for x in log] == ["IMAP4_SSL4", "login", "SMTP4", "starttls", "login"]


@pytest.mark.parametrize("error, why", [
    (imaplib.IMAP4.error("AUTHENTICATIONFAILED"), "login"),
    (ssl.SSLError("handshake failed"), "tls"),
    (ConnectionRefusedError("refused"), "unreachable"),
    (ValueError("strange answer"), "refused"),
])
def test_a_refusal_of_the_server_is_named_by_its_cause(log, error, why):
    _Conn.fail_login = error
    with pytest.raises(_net.NetError) as e:
        _net.Smtp().check(box())
    assert e.value.why == why, "причина отказа ящика названа не та"
    assert e.value.said, "ответ сервера потерян"


def test_unread_letters_are_looked_for_in_the_spam_folders_too_and_marked_seen(log):
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org")], "Spam": [("CODE-DUMMY2", "b@example.org")]}
    got = _net.Smtp().unread(box(), 10)
    assert got == [("CODE-DUMMY1", "a@example.org"), ("CODE-DUMMY2", "b@example.org")], \
        "письмо с кодом в папке «спам» не найдено"
    assert ("seen", "INBOX", 1) in log and ("seen", "Spam", 1) in log, "прочитанное не помечено прочитанным"


def test_unread_letters_stop_at_the_limit(log):
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org"), ("CODE-DUMMY2", "b@example.org")],
                     "Junk": [("CODE-DUMMY3", "c@example.org")]}
    assert _net.Smtp().unread(box(), 1) == [("CODE-DUMMY1", "a@example.org")]


# ── сбой посреди обхода: снятое не теряется ──────────────────────────────────
# Письмо помечается прочитанным, как только снято: отказ всего обхода терял бы его код навсегда — следующий
# обход ищет только непрочитанные. Срок ответа сервера приходит голым `OSError` (`TimeoutError`).

def test_a_timeout_on_a_later_folder_gives_the_letters_taken_before_it(log):
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org")], "Spam": [("CODE-DUMMY2", "b@example.org")]}
    _Conn.fail_select = {"Junk": TimeoutError("timed out")}
    got = _net.Smtp().unread(box(), 10)
    assert got == [("CODE-DUMMY1", "a@example.org")], "снятое письмо пропало при сбое на следующей папке"
    assert ("seen", "INBOX", 1) in log


def test_a_failure_on_the_second_letter_gives_the_first(log):
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org"), ("CODE-DUMMY2", "b@example.org")]}
    _Conn.fail_fetch = {("INBOX", 2): TimeoutError("timed out")}
    assert _net.Smtp().unread(box(), 10) == [("CODE-DUMMY1", "a@example.org")]


def test_a_failure_before_any_letter_is_taken_is_a_refusal(log):
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org")]}
    _Conn.fail_fetch = {("INBOX", 1): TimeoutError("timed out")}
    with pytest.raises(_net.NetError) as e:
        _net.Smtp().unread(box(), 10)
    assert e.value.why == "unreachable" and not [x for x in log if x[0] == "seen"]


def test_the_limit_counts_over_all_folders(log):
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org")],
                     "Junk": [("CODE-DUMMY2", "b@example.org"), ("CODE-DUMMY3", "c@example.org")]}
    assert _net.Smtp().unread(box(), 2) == [("CODE-DUMMY1", "a@example.org"), ("CODE-DUMMY2", "b@example.org")]
    assert ("seen", "Junk", 2) not in log, "письмо сверх предела помечено прочитанным"


def test_a_letter_marked_seen_without_an_answer_is_still_given(log):
    """Сервер отметку применил, ответ не пришёл в срок: письмо уже прочитано, и отказ потерял бы код."""
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org")]}
    _Conn.fail_store = {("INBOX", 1): TimeoutError("timed out")}
    assert _net.Smtp().unread(box(), 10) == [("CODE-DUMMY1", "a@example.org")]
    assert ("seen", "INBOX", 1) in log


def test_a_failed_mark_on_a_later_letter_keeps_it_and_the_ones_before(log):
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org"), ("CODE-DUMMY2", "b@example.org")]}
    _Conn.fail_store = {("INBOX", 2): TimeoutError("timed out")}
    assert _net.Smtp().unread(box(), 10) == [("CODE-DUMMY1", "a@example.org"), ("CODE-DUMMY2", "b@example.org")]


@pytest.mark.parametrize("subject", ["=?unknown-8bit?B?3O3u4w==?=", "=?utf-8?b?a?="], ids=["codec", "base64"])
def test_a_letter_with_an_unreadable_subject_does_not_stop_the_round(log, subject):
    """Чужое письмо первым в ящике: оно отмечается прочитанным, и письмо с кодом за ним читается — иначе каждый
    следующий обход упирался бы в него, и выхода из приостановки письмом не было бы ни у кого."""
    _Conn.folders = {"INBOX": [(subject, "x@example.org"), ("CODE-DUMMY1", "a@example.org")]}
    got = _net.Smtp().unread(box(), 10)
    assert got[-1] == ("CODE-DUMMY1", "a@example.org") and len(got) == 2
    assert ("seen", "INBOX", 1) in log and ("seen", "INBOX", 2) in log


def test_a_broken_connection_is_not_a_missing_folder(log):
    _Conn.folders = {"INBOX": [("CODE-DUMMY1", "a@example.org")]}
    _Conn.fail_select = {"INBOX": imaplib.IMAP4.abort("socket error: EOF")}
    with pytest.raises(_net.NetError) as e:
        _net.Smtp().unread(box(), 10)
    assert e.value.why == "unreachable", "обрыв назван отказом входа"


def test_a_folder_name_with_a_space_is_quoted(log):
    _Conn.folders = {'"Junk E-mail"': [("CODE-DUMMY2", "b@example.org")]}
    assert _net.Smtp().unread(box(), 10) == [("CODE-DUMMY2", "b@example.org")]
