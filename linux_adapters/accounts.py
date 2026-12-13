"""Linux system user and filesystem quota adapter (P0-B)."""
from pathlib import Path
from typing import Any

from .base import AdapterError, CommandRunner, validate_unix_username


class UnixAccountAdapter:
    """Manages isolated Linux accounts, home permissions, suspension, and disk quotas."""

    def __init__(self, runner: CommandRunner, home_base: Path = Path('/home'), quota_fs: str = '/'):
        self.runner = runner
        self.home_base = home_base
        self.quota_fs = quota_fs

    def _exec(self, argv: list[str]) -> None:
        res = self.runner.run(argv)
        if res.returncode != 0:
            raise AdapterError(f'فشل تنفيذ أمر النظام {" ".join(argv)}: {res.stderr or res.returncode}')

    def provision(self, username: str, disk_mb: int, shell: str = '/sbin/nologin') -> dict[str, Any]:
        user = validate_unix_username(username)
        if disk_mb < 10 or disk_mb > 10485760:
            raise AdapterError('حد القرص غير صالح')
        if shell not in ('/sbin/nologin', '/bin/false', '/bin/bash'):
            raise AdapterError('صدفة المستخدم غير مسموحة')
        home = (self.home_base / user).as_posix()
        self._exec(['useradd', '--create-home', '--home-dir', home, '--shell', shell, user])
        self._exec(['chmod', '0710', home])
        soft_kb = int(disk_mb) * 1024
        hard_kb = int(soft_kb * 1.05)
        self._exec(['setquota', '-u', user, str(soft_kb), str(hard_kb), '0', '0', self.quota_fs])
        return {'username': user, 'home': home, 'disk_mb': disk_mb, 'status': 'active'}

    def suspend(self, username: str) -> dict[str, Any]:
        user = validate_unix_username(username)
        self._exec(['usermod', '--lock', '--expiredate', '1', user])
        return {'username': user, 'status': 'suspended'}

    def unsuspend(self, username: str) -> dict[str, Any]:
        user = validate_unix_username(username)
        self._exec(['usermod', '--unlock', '--expiredate', '', user])
        return {'username': user, 'status': 'active'}

    def deprovision(self, username: str, remove_home: bool = False) -> dict[str, Any]:
        user = validate_unix_username(username)
        argv = ['userdel']
        if remove_home:
            argv.append('--remove')
        argv.append(user)
        self._exec(argv)
        return {'username': user, 'status': 'deleted'}
