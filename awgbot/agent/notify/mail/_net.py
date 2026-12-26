"""_net.py — сеть модуля notify.mail: вход по IMAP и SMTP, отправка письма, чтение непрочитанных.

Тонкий слой над `imaplib`/`smtplib` стандартной библиотеки, только по IPv4 (`common/net4`): соединение
не дольше 5 с (неудача соединения повторяется), запрос — не дольше 10 с. Портов на хосте не
открывается: модуль сам ходит на почтовый сервер. TLS — по порту: SMTP 465 — сразу, прочие — STARTTLS;
IMAP 143 — STARTTLS, прочие (993) — сразу (STARTTLS на 465 висел до срока: сервер ждёт рукопожатия).

Непрочитанные письма: тело письма не читается вовсе (дешевле и меньше поверхность) — только тема и
отправитель; письмо помечается прочитанным тем же проходом. Смотрятся «Входящие» и известные папки
«спам»: письмо с кодом могло попасть под спам-фильтр провайдера (секрет — только код в теме, читать
спам не опаснее входящих); папки, которой нет, — пропускается. Сбой посреди обхода (срок ответа,
обрыв) не теряет уже снятое: письмо могло уже стать прочитанным, и следующий обход его не найдёт, —
поэтому письмо идёт в выдачу, как только прочитан его заголовок (до отметки прочитанным: сервер мог
отметку применить, а ответ не прислать), и снятые до сбоя письма отдаются; отказ — только если не
снято ни одного. Письмо, отданное без отметки, придёт ещё раз — повтор безвреден: код уже погашен.

Отказ сервера — исключение `NetError` с кодом причины (`CheckWhy`) и ответом сервера как есть:
решает, отказ это или ответ, вызывающий.
"""
from __future__ import annotations

import email
import email.utils
import imaplib
import logging
import smtplib
import ssl
from email.errors import HeaderParseError
from email.header import decode_header
from email.message import EmailMessage
from typing import Any, Final, Protocol, Sequence

from awgbot.agent.notify.mail.model import CheckWhy, Draft
from awgbot.common import net4

log = logging.getLogger("awgbot.agent.mail")

TIMEOUT_S = 10.0                       # запрос к почтовому серверу — не дольше
SMTPS_PORT: Final = 465
IMAP_STARTTLS_PORT: Final = 143
SUBJECT_MAX: Final = 200
SENDER_MAX: Final = 254
# папки, где ищутся непрочитанные письма с кодом; несуществующие пропускаются
MAILBOXES: Final = ("INBOX", "Junk", "Spam", "Junk E-mail", "INBOX.Junk", "INBOX.Spam", "[Gmail]/Spam")


class NetError(Exception):
    """Почтовый сервер не дал сделать шаг: `why` — код причины, `said` — что ответил сервер."""

    def __init__(self, why: CheckWhy, said: str) -> None:
        super().__init__(said)
        self.why: Final = why
        self.said: Final = said


class Net(Protocol):
    """Сеть модуля — то, что получает сборка (`Smtp()`; тестам — подставная)."""

    def check(self, box: Draft) -> None:
        """Вход по IMAP, затем по SMTP, без отправки; не вошёл — `NetError`."""

    def send(self, box: Draft, to: str, subject: str, body: str, files: Sequence[tuple[str, bytes]]) -> None:
        """Письмо с ящика; не ушло — `NetError`."""

    def unread(self, box: Draft, limit: int) -> list[tuple[str, str]]:
        """Непрочитанные письма — (тема, отправитель), каждое помечено прочитанным; сбой после
        первого снятого письма (и на его отметке) — снятые до сбоя; не снято ни одного — `NetError`."""


def _said(e: BaseException) -> str:
    """Текст системы из исключения IMAP/SMTP. Исключение без своей строки с несколькими аргументами
    (`SMTPResponseException(код, b'ответ')`) печатается кортежем — ответ сервера в нём байтами, их
    декодируем; у исключения со своей строкой (`OSError`) и с одним аргументом — его строка как есть."""
    text = str(e)
    if len(e.args) > 1 and text == str(e.args):
        parts = (a.decode("utf-8", "replace") if isinstance(a, bytes) else a for a in e.args)
        text = "(" + ", ".join(repr(a) for a in parts) + ")"
    return text or type(e).__name__


def _why(e: BaseException) -> CheckWhy:
    """Код причины: имя или пароль не приняты — `login`; TLS — `tls`; до сервера не дойти —
    `unreachable`; сервер отказал иначе — `refused`."""
    if isinstance(e, imaplib.IMAP4.abort):                # обрыв соединения — тоже `IMAP4.error`, но не отказ входа
        return "unreachable"
    if isinstance(e, (imaplib.IMAP4.error, smtplib.SMTPAuthenticationError)):
        return "login"
    if isinstance(e, ssl.SSLError):
        return "tls"
    if isinstance(e, (OSError, smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError)):
        return "unreachable"
    return "refused"


def _ctx() -> ssl.SSLContext:
    return ssl.create_default_context()


def smtp_open(box: Draft, timeout: float = TIMEOUT_S) -> smtplib.SMTP:
    """Соединение SMTP под шифрованием по порту, ещё без входа."""
    if int(box.smtp_port) == SMTPS_PORT:
        return net4.SMTP_SSL4(box.smtp_host, int(box.smtp_port), timeout=timeout, context=_ctx())
    s = net4.SMTP4(box.smtp_host, int(box.smtp_port), timeout=timeout)
    try:
        s.starttls(context=_ctx())
    except BaseException:
        s.close()
        raise
    return s


def imap_open(box: Draft, timeout: float = TIMEOUT_S) -> imaplib.IMAP4:
    """Соединение IMAP под шифрованием по порту, ещё без входа."""
    if int(box.imap_port) == IMAP_STARTTLS_PORT:
        conn = net4.IMAP44(box.imap_host, int(box.imap_port), timeout=timeout)
        try:
            conn.starttls(ssl_context=_ctx())
        except BaseException:
            try:
                conn.shutdown()
            except OSError:
                pass
            raise
        return conn
    return net4.IMAP4_SSL4(box.imap_host, int(box.imap_port), ssl_context=_ctx(), timeout=timeout)


def _logout(conn: imaplib.IMAP4) -> None:
    try:
        conn.logout()
    except Exception:                                    # noqa: BLE001 — выход без входа тоже бывает
        pass


def _subject(raw: str) -> str:
    """Тема с учётом MIME-кодирования заголовка. Кодировку называет отправитель: незнакомая — как UTF-8, а заголовок,
    который не разобрать, — сырым текстом: письмо с такой темой не должно останавливать обход ящика."""
    if not raw:
        return ""
    try:
        chunks = decode_header(raw)
    except (ValueError, HeaderParseError):
        return raw.strip()
    parts: list[str] = []
    for chunk, enc in chunks:
        if not isinstance(chunk, bytes):
            parts.append(chunk)
            continue
        try:
            parts.append(chunk.decode(enc or "utf-8", errors="replace"))
        except (LookupError, ValueError):
            parts.append(chunk.decode("utf-8", errors="replace"))
    return "".join(parts).strip()


def _letter(head: bytes) -> tuple[str, str]:
    """(тема, отправитель) письма по заголовку; не разобрать — пусто: письмо чужое, его код всё равно не наш."""
    try:
        hdr = email.message_from_bytes(head)
        return (_subject(str(hdr.get("Subject", "")))[:SUBJECT_MAX],
                email.utils.parseaddr(str(hdr.get("From", "")))[1][:SENDER_MAX])
    except Exception as e:                               # noqa: BLE001 — разбор чужого ввода стандартной библиотекой
        log.info("письмо ящика не разобрано: %s", type(e).__name__)
        return "", ""


class Smtp:
    """Почтовый сервер установки — стандартной библиотекой."""

    def check(self, box: Draft) -> None:
        try:
            conn = imap_open(box)
        except Exception as e:                           # noqa: BLE001 — любой отказ соединения — код причины
            raise NetError(_why(e), f"IMAP {box.imap_host}:{box.imap_port}: {_said(e)}") from e
        try:
            conn.login(box.login, box.password)
        except Exception as e:                           # noqa: BLE001
            raise NetError(_why(e), f"IMAP: {_said(e)}") from e
        finally:
            _logout(conn)
        try:
            with smtp_open(box) as s:
                s.login(box.login, box.password)
        except Exception as e:                           # noqa: BLE001
            raise NetError(_why(e), f"SMTP {box.smtp_host}:{box.smtp_port}: {_said(e)}") from e

    def send(self, box: Draft, to: str, subject: str, body: str, files: Sequence[tuple[str, bytes]]) -> None:
        msg = EmailMessage()
        msg["From"] = box.login
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        for name, raw in files:
            msg.add_attachment(raw, maintype="application", subtype="octet-stream", filename=name)
        try:
            with smtp_open(box) as s:
                s.login(box.login, box.password)
                s.send_message(msg)
        except Exception as e:                           # noqa: BLE001
            raise NetError(_why(e), _said(e)) from e

    def unread(self, box: Draft, limit: int) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        try:
            conn = imap_open(box)
        except Exception as e:                           # noqa: BLE001
            raise NetError(_why(e), f"IMAP {box.imap_host}:{box.imap_port}: {_said(e)}") from e
        try:
            conn.login(box.login, box.password)
            for folder in MAILBOXES:
                if len(out) >= limit:
                    break
                try:
                    # имя с пробелом imaplib сам в кавычки не берёт
                    typ, _ = conn.select(f'"{folder}"' if " " in folder else folder)
                except imaplib.IMAP4.abort:
                    raise                                # соединения больше нет — это не «папки нет»
                except imaplib.IMAP4.error:
                    continue                             # папки нет — пропускаем
                if typ == "OK":
                    _scan(conn, limit, out)
        except Exception as e:                           # noqa: BLE001
            if not out:
                raise NetError(_why(e), f"IMAP: {_said(e)}") from e
            # снятое могло уже стать прочитанным: отказ потерял бы письма с кодом навсегда
            log.warning("ящик прочитан не до конца (%s): отданы письма, снятые до сбоя, — %d", _said(e), len(out))
        finally:
            _logout(conn)
        return out


def _scan(conn: imaplib.IMAP4, limit: int, out: list[tuple[str, str]]) -> None:
    """Непрочитанные письма уже выбранной папки — в общий список обхода `out`, пока в нём меньше
    `limit`: только заголовки (`BODY.PEEK[HEADER]` прочитанным не помечает), отметка прочитанного —
    явно, каждому. Список общий, а не свой у папки: снятое до сбоя на следующем письме не теряется."""
    typ, data = conn.search(None, "UNSEEN")
    if typ != "OK" or not data or not data[0]:
        return
    for num in data[0].split()[:max(0, limit - len(out))]:
        typ, fetched = conn.fetch(num, "(BODY.PEEK[HEADER])")
        head: Any = fetched[0] if typ == "OK" and fetched else None
        if not isinstance(head, tuple) or len(head) < 2 or not isinstance(head[1], bytes):
            continue
        # в выдачу — до отметки: сервер мог отметку применить, а ответ не прислать в срок
        out.append(_letter(head[1]))
        conn.store(num, "+FLAGS", "\\Seen")              # обработано в любом случае


__all__ = ["MAILBOXES", "Net", "NetError", "Smtp", "imap_open", "smtp_open"]
