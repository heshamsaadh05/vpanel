"""Unified runtime bridge switching cleanly between real Linux execution and local dev mode."""
import os
import platform
import re
import shutil
from pathlib import Path
from typing import Any

from .accounts import UnixAccountAdapter
from .base import CommandRunner, DryRunRunner, SubprocessRunner
from .databases import MariaDbAdapter
from .dns import BindDnsAdapter
from .ssl_acme import CertbotSslAdapter
from .web import NginxPhpFpmAdapter


def derive_unix_username(domain: str, account_id: str) -> str:
    """Derive a valid, deterministic Linux username (3-16 lowercase alnum chars)."""
    base = re.sub(r'[^a-z0-9]', '', str(domain).split('.')[0].lower())
    if not base or not base[0].isalpha():
        base = 'u' + base
    if len(base) < 3:
        base = (base + re.sub(r'[^a-z0-9]', '', account_id.lower()))[:8]
    return base[:12]


class ExecutionRuntime:
    """Facade exposing Web, SSL, MariaDB, Unix Account, and live OS telemetry."""

    def __init__(self, mode: str | None = None, runner: CommandRunner | None = None):
        env_mode = (mode or os.environ.get('MADAR_EXECUTION_MODE', 'local')).strip().lower()
        self.mode = 'linux' if env_mode == 'linux' else 'local'
        self.is_live = self.mode == 'linux' and os.name != 'nt'
        self.runner: CommandRunner = runner or (SubprocessRunner(timeout_seconds=45) if self.is_live else DryRunRunner())

        nginx_dir = Path(os.environ.get('MADAR_NGINX_DIR', '/etc/nginx/conf.d'))
        fpm_dir = Path(os.environ.get('MADAR_FPM_DIR', '/etc/php-fpm.d'))
        home_base = Path(os.environ.get('MADAR_HOME_BASE', '/home'))
        ssl_dir = Path(os.environ.get('MADAR_SSL_DIR', '/etc/vpanel/ssl'))
        mysql_bin = os.environ.get('MADAR_MYSQL_BIN', 'mariadb')

        self.accounts = UnixAccountAdapter(self.runner, home_base=home_base)
        self.web = NginxPhpFpmAdapter(self.runner, nginx_dir=nginx_dir, fpm_pool_dir=fpm_dir, home_base=home_base)
        self.databases = MariaDbAdapter(self.runner, mysql_bin=mysql_bin)
        self.dns = BindDnsAdapter(self.runner)
        self.ssl = CertbotSslAdapter(self.runner, cert_root=ssl_dir)

    def _service_active(self, unit: str) -> str:
        if not self.is_live:
            return 'simulated'
        res = self.runner.run(['systemctl', 'is-active', unit])
        out = (res.stdout or '').strip().lower()
        return 'active' if res.returncode == 0 and out == 'active' else (out or 'inactive')

    def collect_live_telemetry(self) -> dict[str, Any]:
        """Return real OS telemetry (Load, RAM, Disk, OS, Uptime, Services)."""
        disk_root = '/' if os.name != 'nt' else Path.cwd().anchor
        usage = shutil.disk_usage(disk_root)
        disk_total_gb = round(usage.total / (1024 ** 3), 2)
        disk_used_gb = round(usage.used / (1024 ** 3), 2)
        disk_pct = round((usage.used / max(1, usage.total)) * 100, 1)

        load_avg = '0.00 0.00 0.00'
        mem_total_mb = 0
        mem_used_mb = 0
        mem_pct = 0.0
        uptime_seconds = 0

        if os.name != 'nt':
            try:
                parts = Path('/proc/loadavg').read_text(encoding='utf-8').split()
                load_avg = ' '.join(parts[:3])
            except OSError:
                pass
            try:
                meminfo: dict[str, int] = {}
                for line in Path('/proc/meminfo').read_text(encoding='utf-8').splitlines():
                    if ':' in line:
                        k, v = line.split(':', 1)
                        meminfo[k.strip()] = int(v.strip().split()[0])
                total_kb = meminfo.get('MemTotal', 0)
                avail_kb = meminfo.get('MemAvailable', meminfo.get('MemFree', 0))
                if total_kb > 0:
                    mem_total_mb = round(total_kb / 1024)
                    mem_used_mb = round((total_kb - avail_kb) / 1024)
                    mem_pct = round(((total_kb - avail_kb) / total_kb) * 100, 1)
            except OSError:
                pass
            try:
                uptime_seconds = int(float(Path('/proc/uptime').read_text(encoding='utf-8').split()[0]))
            except OSError:
                pass

        return {
            'execution_mode': 'linux-live' if self.is_live else 'local-sandbox',
            'os_name': f'{platform.system()} {platform.release()}',
            'cpu_count': os.cpu_count() or 1,
            'load_avg': load_avg,
            'mem_total_mb': mem_total_mb,
            'mem_used_mb': mem_used_mb,
            'mem_pct': mem_pct,
            'disk_total_gb': disk_total_gb,
            'disk_used_gb': disk_used_gb,
            'disk_pct': disk_pct,
            'uptime_seconds': uptime_seconds,
            'core_services': {
                'nginx': self._service_active('nginx'),
                'mariadb': self._service_active('mariadb'),
                'php_fpm': self._service_active(os.environ.get('MADAR_FPM_SERVICE', 'php-fpm')),
            },
        }


_RUNTIME: ExecutionRuntime | None = None


def get_runtime() -> ExecutionRuntime:
    global _RUNTIME
    if _RUNTIME is None:
        _RUNTIME = ExecutionRuntime()
    return _RUNTIME
