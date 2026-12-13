"""Linux hosting stack adapters (P0-B) with strict input validation and rollback."""
from .accounts import UnixAccountAdapter
from .base import AdapterError, CommandResult, CommandRunner, DryRunRunner, SubprocessRunner
from .databases import MariaDbAdapter
from .dns import BindDnsAdapter
from .reconcile import register_linux_handlers
from .runtime import ExecutionRuntime, derive_unix_username, get_runtime
from .ssl_acme import CertbotSslAdapter
from .web import NginxPhpFpmAdapter

__all__ = [
    'AdapterError',
    'BindDnsAdapter',
    'CertbotSslAdapter',
    'CommandResult',
    'CommandRunner',
    'DryRunRunner',
    'ExecutionRuntime',
    'MariaDbAdapter',
    'NginxPhpFpmAdapter',
    'SubprocessRunner',
    'UnixAccountAdapter',
    'derive_unix_username',
    'get_runtime',
    'register_linux_handlers',
]
