"""Nginx virtual-host and PHP-FPM per-tenant pool adapter with atomic rollback."""
from pathlib import Path
from typing import Any

from .base import (
    AdapterError,
    CommandRunner,
    atomic_write_text,
    restore_text,
    validate_domain,
    validate_php_version,
    validate_unix_username,
)


class NginxPhpFpmAdapter:
    """Renders isolated Nginx vhost + PHP-FPM pool configs, tests syntax, reloads, and rolls back on error."""

    def __init__(
        self,
        runner: CommandRunner,
        nginx_dir: Path = Path('/etc/nginx/conf.d'),
        fpm_pool_dir: Path = Path('/etc/php-fpm.d'),
        home_base: Path = Path('/home'),
    ):
        self.runner = runner
        self.nginx_dir = nginx_dir
        self.fpm_pool_dir = fpm_pool_dir
        self.home_base = home_base

    def _ensure_pool_user(self, user: str) -> None:
        check = self.runner.run(['id', '-u', user])
        if check.returncode != 0:
            self._run_checked(['useradd', '--no-create-home', '--shell', '/sbin/nologin', '--system', user])

    def render_fpm_pool(
        self,
        username: str,
        php_version: str,
        max_children: int = 8,
        memory_limit: str = '256M',
        upload_max_filesize: str = '64M',
        extra_open_basedir: str = '',
    ) -> str:
        user = validate_unix_username(username)
        ver = validate_php_version(php_version)
        sock = f'/run/php-fpm/{user}-{ver}.sock'
        home = (self.home_base / user).as_posix()
        basedir = f'{home}:{extra_open_basedir}:/tmp' if extra_open_basedir else f'{home}:/tmp'
        mem = memory_limit if memory_limit and all(c.isalnum() for c in memory_limit) else '256M'
        upl = upload_max_filesize if upload_max_filesize and all(c.isalnum() for c in upload_max_filesize) else '64M'
        return (
            f'[{user}]\n'
            f'user = {user}\n'
            f'group = {user}\n'
            f'listen = {sock}\n'
            f'listen.owner = nginx\n'
            f'listen.group = {user}\n'
            f'listen.mode = 0660\n'
            f'pm = dynamic\n'
            f'pm.max_children = {int(max_children)}\n'
            f'pm.start_servers = 2\n'
            f'pm.min_spare_servers = 1\n'
            f'pm.max_spare_servers = 4\n'
            f'php_admin_value[memory_limit] = {mem}\n'
            f'php_admin_value[upload_max_filesize] = {upl}\n'
            f'php_admin_value[post_max_size] = {upl}\n'
            f'php_admin_value[open_basedir] = {basedir}\n'
            f'php_admin_value[disable_functions] = exec,passthru,shell_exec,system,proc_open,popen\n'
        )

    def render_nginx_vhost(
        self,
        domain: str,
        username: str,
        php_version: str,
        ssl_cert: str | None = None,
        ssl_key: str | None = None,
        docroot: str = 'public_html',
        redirects: list[dict[str, Any]] | None = None,
        gzip_enabled: bool = True,
    ) -> str:
        dom = validate_domain(domain)
        user = validate_unix_username(username)
        ver = validate_php_version(php_version)
        clean_doc = docroot.strip().lstrip('/') or 'public_html'
        if '..' in clean_doc or any(c in clean_doc for c in ('\n', '\r', ';', '{', '}')):
            raise AdapterError('مسار مجلد الموقع غير صالح')
        root = (self.home_base / user / clean_doc).as_posix()
        sock = f'unix:/run/php-fpm/{user}-{ver}.sock'
        ssl_block = ''
        if ssl_cert and ssl_key:
            if any(c in ssl_cert + ssl_key for c in ('\n', '\r', ';', '{', '}')):
                raise AdapterError('مسار شهادة SSL غير صالح')
            ssl_block = (
                '    listen 443 ssl http2;\n'
                f'    ssl_certificate {ssl_cert};\n'
                f'    ssl_certificate_key {ssl_key};\n'
            )
        redir_block = ''
        for r in (redirects or []):
            spath = str(r.get('source_path', '/')).strip()
            turl = str(r.get('target_url', '')).strip()
            code = int(r.get('status_code', 301))
            if spath.startswith('/') and turl.startswith(('http://', 'https://')) and code in (301, 302):
                if not any(c in spath + turl for c in ('\n', '\r', ';', '{', '}')):
                    redir_block += f'    location = {spath} {{ return {code} {turl}; }}\n'
        gzip_line = '    gzip on;\n' if gzip_enabled else '    gzip off;\n'
        return (
            'server {\n'
            '    listen 80;\n'
            f'{ssl_block}'
            f'    server_name {dom} www.{dom};\n'
            f'    root {root};\n'
            '    index index.php index.html;\n'
            f'{gzip_line}'
            '    location ^~ /.well-known/acme-challenge/ {\n'
            '        allow all;\n'
            '    }\n'
            f'{redir_block}'
            '    location / {\n'
            '        try_files $uri $uri/ /index.php?$query_string;\n'
            '    }\n'
            '    location ~ \\.php$ {\n'
            '        include fastcgi_params;\n'
            '        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;\n'
            f'        fastcgi_pass {sock};\n'
            '    }\n'
            '    location ~ /\\. {\n'
            '        deny all;\n'
            '    }\n'
            '}\n'
        )

    def _run_checked(self, argv: list[str]) -> None:
        res = self.runner.run(argv)
        if res.returncode != 0:
            raise AdapterError(f'فشل {" ".join(argv)}: {res.stderr or res.returncode}')

    def apply_vhost(
        self,
        domain: str,
        username: str,
        php_version: str = '8.2',
        max_children: int = 8,
        ssl_cert: str | None = None,
        ssl_key: str | None = None,
        docroot: str = 'public_html',
        redirects: list[dict[str, Any]] | None = None,
        gzip_enabled: bool = True,
        memory_limit: str = '256M',
        upload_max_filesize: str = '64M',
        account_home: Path | None = None,
    ) -> dict[str, Any]:
        dom = validate_domain(domain)
        user = validate_unix_username(username)
        ver = validate_php_version(php_version)
        self._ensure_pool_user(user)
        extra_basedir = ''
        if account_home is not None:
            extra_basedir = account_home.as_posix()
            home_link = self.home_base / user
            try:
                if not home_link.exists() or home_link.is_symlink():
                    if home_link.is_symlink():
                        home_link.unlink()
                    home_link.parent.mkdir(parents=True, exist_ok=True)
                    home_link.symlink_to(account_home)
            except OSError:
                pass

        pool_path = self.fpm_pool_dir / f'{user}.conf'
        vhost_path = self.nginx_dir / f'{dom}.conf'
        prev_pool = atomic_write_text(
            pool_path,
            self.render_fpm_pool(
                user, ver, max_children=max_children,
                memory_limit=memory_limit, upload_max_filesize=upload_max_filesize,
                extra_open_basedir=extra_basedir,
            ),
        )
        prev_vhost = None
        try:
            prev_vhost = atomic_write_text(
                vhost_path,
                self.render_nginx_vhost(
                    dom, user, ver,
                    ssl_cert=ssl_cert, ssl_key=ssl_key,
                    docroot=docroot, redirects=redirects, gzip_enabled=gzip_enabled,
                ),
            )
            self._run_checked(['php-fpm', '-t'])
            self._run_checked(['nginx', '-t'])
            self._run_checked(['systemctl', 'reload', 'php-fpm'])
            self._run_checked(['systemctl', 'reload', 'nginx'])
        except Exception as error:
            restore_text(vhost_path, prev_vhost)
            restore_text(pool_path, prev_pool)
            raise AdapterError(f'تم التراجع عن إعداد الويب بعد فشل التحقق أو إعادة التحميل: {error}') from error

        return {
            'domain': dom,
            'username': user,
            'php_version': ver,
            'vhost_path': vhost_path.as_posix(),
            'pool_path': pool_path.as_posix(),
            'status': 'active',
        }

    def remove_vhost(self, domain: str) -> dict[str, Any]:
        dom = validate_domain(domain)
        vhost_path = self.nginx_dir / f'{dom}.conf'
        if vhost_path.exists():
            prev = vhost_path.read_text(encoding='utf-8')
            vhost_path.unlink()
            try:
                self._run_checked(['nginx', '-t'])
                self._run_checked(['systemctl', 'reload', 'nginx'])
            except Exception as error:
                restore_text(vhost_path, prev)
                raise AdapterError(f'تعذر إزالة Vhost وإعادة تحميل Nginx: {error}') from error
        return {'domain': dom, 'status': 'deleted'}
