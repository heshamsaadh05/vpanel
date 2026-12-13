"""Base primitives, strict OS-safe validators, and command runner abstractions."""
import os
import re
import secrets
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

UNIX_USER_RE = re.compile(r'^[a-z][a-z0-9]{2,15}$')
DOMAIN_RE = re.compile(r'^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')
DB_IDENT_RE = re.compile(r'^[a-z][a-z0-9_]{2,47}$')
PHP_VER_RE = re.compile(r'^(8\.[0-4]|7\.4)$')
IPV4_RE = re.compile(r'^(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)$')
RESERVED_USERS = frozenset({'root', 'daemon', 'bin', 'sys', 'nobody', 'www-data', 'nginx', 'apache', 'mysql', 'postgres', 'named', 'postfix', 'dovecot'})


class AdapterError(RuntimeError):
    """Raised when validation, command execution, or rollback fails."""


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str = ''
    stderr: str = ''


class CommandRunner(Protocol):
    def run(self, argv: Sequence[str], input_text: str | None = None) -> CommandResult:
        ...


class SubprocessRunner:
    """Executes fixed argument vectors with shell=False and explicit timeout."""

    def __init__(self, timeout_seconds: int = 30):
        self.timeout_seconds = timeout_seconds

    def run(self, argv: Sequence[str], input_text: str | None = None) -> CommandResult:
        cmd = [str(part) for part in argv]
        if not cmd:
            raise AdapterError('Empty command vector')
        proc = subprocess.run(
            cmd,
            input=input_text,
            capture_output=True,
            text=True,
            shell=False,
            timeout=self.timeout_seconds,
        )
        return CommandResult(cmd, proc.returncode, proc.stdout, proc.stderr)


@dataclass
class DryRunRunner:
    """Deterministic in-memory command recorder for tests and preflight previews."""

    history: list[CommandResult] = field(default_factory=list)
    fail_on: dict[str, tuple[int, str]] = field(default_factory=dict)

    def run(self, argv: Sequence[str], input_text: str | None = None) -> CommandResult:
        cmd = [str(part) for part in argv]
        joined = ' '.join(cmd)
        for pattern, (code, err) in self.fail_on.items():
            if pattern in joined:
                res = CommandResult(cmd, code, '', err)
                self.history.append(res)
                return res
        res = CommandResult(cmd, 0, 'ok', '')
        self.history.append(res)
        return res


def validate_unix_username(username: str) -> str:
    if not isinstance(username, str) or not UNIX_USER_RE.fullmatch(username) or username in RESERVED_USERS:
        raise AdapterError(f'اسم مستخدم Linux غير صالح أو محجوز: {username!r}')
    return username


def validate_domain(domain: str) -> str:
    if not isinstance(domain, str) or not DOMAIN_RE.fullmatch(domain.lower()):
        raise AdapterError(f'اسم نطاق غير صالح: {domain!r}')
    return domain.lower()


def validate_db_identifier(name: str) -> str:
    if not isinstance(name, str) or not DB_IDENT_RE.fullmatch(name):
        raise AdapterError(f'معرّف قاعدة البيانات غير صالح: {name!r}')
    return name


def validate_php_version(version: str) -> str:
    if not isinstance(version, str) or not PHP_VER_RE.fullmatch(version):
        raise AdapterError(f'إصدار PHP غير مدعوم: {version!r}')
    return version


def validate_ipv4(address: str) -> str:
    if not isinstance(address, str) or not IPV4_RE.fullmatch(address):
        raise AdapterError(f'عنوان IPv4 غير صالح: {address!r}')
    return address


def atomic_write_text(path: Path, content: str, mode: int = 0o644) -> str | None:
    """Atomically write config file and return previous text if file existed."""
    previous = path.read_text(encoding='utf-8') if path.exists() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.tmp-{secrets.token_hex(8)}')
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return previous


def restore_text(path: Path, previous: str | None) -> None:
    if previous is None:
        path.unlink(missing_ok=True)
    else:
        atomic_write_text(path, previous)
