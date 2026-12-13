"""MariaDB/MySQL isolated tenant database and user provisioning adapter."""
from typing import Any

from .base import AdapterError, CommandRunner, validate_db_identifier


class MariaDbAdapter:
    """Provisions per-tenant databases and least-privilege DB users without shell interpolation."""

    ALLOWED_PRIVILEGES = frozenset({
        'ALL PRIVILEGES', 'SELECT', 'INSERT', 'UPDATE', 'DELETE', 'CREATE', 'DROP',
        'ALTER', 'INDEX', 'REFERENCES', 'CREATE TEMPORARY TABLES', 'LOCK TABLES',
        'EXECUTE', 'CREATE VIEW', 'SHOW VIEW', 'CREATE ROUTINE', 'ALTER ROUTINE',
        'EVENT', 'TRIGGER',
    })

    def __init__(self, runner: CommandRunner, mysql_bin: str = 'mariadb', dump_bin: str = 'mariadb-dump', check_bin: str = 'mariadb-check'):
        self.runner = runner
        self.mysql_bin = mysql_bin
        self.dump_bin = dump_bin
        self.check_bin = check_bin

    def _run_sql(self, sql: str) -> str:
        res = self.runner.run([self.mysql_bin, '--batch'], input_text=sql)
        if res.returncode != 0:
            raise AdapterError(f'فشل تنفيذ أمر قاعدة البيانات: {res.stderr or res.returncode}')
        return res.stdout

    def _validate_host(self, host: str) -> str:
        if host not in ('localhost', '127.0.0.1', '%'):
            raise AdapterError('مضيف قاعدة البيانات غير مسموح')
        return host

    def _validate_password(self, password: str) -> str:
        if not password or len(password) < 8 or any(ch in password for ch in ("'", '"', '\\', '\n', '\r', '\x00')):
            raise AdapterError('كلمة مرور قاعدة البيانات غير صالحة أو قصيرة')
        return password

    def create_database(self, db_name: str) -> dict[str, Any]:
        clean_db = validate_db_identifier(db_name)
        self._run_sql(f"CREATE DATABASE IF NOT EXISTS `{clean_db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n")
        return {'database': clean_db, 'status': 'active'}

    def drop_database(self, db_name: str) -> dict[str, Any]:
        clean_db = validate_db_identifier(db_name)
        self._run_sql(f"DROP DATABASE IF EXISTS `{clean_db}`;\n")
        return {'database': clean_db, 'status': 'deleted'}

    def create_user(self, db_user: str, password: str, host: str = 'localhost') -> dict[str, Any]:
        clean_user = validate_db_identifier(db_user)
        clean_host = self._validate_host(host)
        clean_pw = self._validate_password(password)
        sql = (
            f"CREATE USER IF NOT EXISTS '{clean_user}'@'{clean_host}' IDENTIFIED BY '{clean_pw}';\n"
            f"ALTER USER '{clean_user}'@'{clean_host}' IDENTIFIED BY '{clean_pw}';\n"
            "FLUSH PRIVILEGES;\n"
        )
        self._run_sql(sql)
        return {'user': clean_user, 'host': clean_host, 'status': 'active'}

    def drop_user(self, db_user: str, host: str = 'localhost') -> dict[str, Any]:
        clean_user = validate_db_identifier(db_user)
        clean_host = self._validate_host(host)
        self._run_sql(f"DROP USER IF EXISTS '{clean_user}'@'{clean_host}';\nFLUSH PRIVILEGES;\n")
        return {'user': clean_user, 'host': clean_host, 'status': 'deleted'}

    def grant_privileges(self, db_name: str, db_user: str, privileges: list[str], host: str = 'localhost') -> dict[str, Any]:
        clean_db = validate_db_identifier(db_name)
        clean_user = validate_db_identifier(db_user)
        clean_host = self._validate_host(host)
        norm = [p.strip().upper() for p in privileges if p.strip()]
        if not norm or any(p not in self.ALLOWED_PRIVILEGES for p in norm):
            raise AdapterError('قائمة صلاحيات SQL غير صالحة')
        priv_sql = 'ALL PRIVILEGES' if 'ALL PRIVILEGES' in norm else ', '.join(norm)
        # Ignore REVOKE error when user has no prior grant on this database.
        self.runner.run(
            [self.mysql_bin, '--batch'],
            input_text=f"REVOKE ALL PRIVILEGES ON `{clean_db}`.* FROM '{clean_user}'@'{clean_host}';\n",
        )
        sql = (
            f"GRANT {priv_sql} ON `{clean_db}`.* TO '{clean_user}'@'{clean_host}';\n"
            "FLUSH PRIVILEGES;\n"
        )
        self._run_sql(sql)
        return {'database': clean_db, 'user': clean_user, 'privileges': norm, 'status': 'granted'}

    def revoke_privileges(self, db_name: str, db_user: str, host: str = 'localhost') -> dict[str, Any]:
        clean_db = validate_db_identifier(db_name)
        clean_user = validate_db_identifier(db_user)
        clean_host = self._validate_host(host)
        sql = f"REVOKE ALL PRIVILEGES ON `{clean_db}`.* FROM '{clean_user}'@'{clean_host}';\nFLUSH PRIVILEGES;\n"
        self._run_sql(sql)
        return {'database': clean_db, 'user': clean_user, 'status': 'revoked'}

    def check_or_repair_database(self, db_name: str, repair: bool = False) -> dict[str, Any]:
        clean_db = validate_db_identifier(db_name)
        flag = '--auto-repair' if repair else '--check'
        res = self.runner.run([self.check_bin, flag, clean_db])
        if res.returncode != 0:
            raise AdapterError(f'فشل فحص/إصلاح قاعدة البيانات: {res.stderr or res.returncode}')
        return {'database': clean_db, 'action': 'repair' if repair else 'check', 'output': res.stdout.strip() or 'OK'}

    def create_database_and_user(
        self, db_name: str, db_user: str, password: str, host: str = 'localhost'
    ) -> dict[str, Any]:
        clean_db = validate_db_identifier(db_name)
        clean_user = validate_db_identifier(db_user)
        if host not in ('localhost', '127.0.0.1'):
            raise AdapterError('مضيف قاعدة البيانات المسموح محلي فقط')
        if not password or len(password) < 12 or any(ch in password for ch in ("'", '"', '\\', '\n', '\r', '\x00')):
            raise AdapterError('كلمة مرور قاعدة البيانات غير صالحة أو قصيرة')

        sql = (
            f"CREATE DATABASE IF NOT EXISTS `{clean_db}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n"
            f"CREATE USER IF NOT EXISTS '{clean_user}'@'{host}' IDENTIFIED BY '{password}';\n"
            f"GRANT ALL PRIVILEGES ON `{clean_db}`.* TO '{clean_user}'@'{host}';\n"
            "FLUSH PRIVILEGES;\n"
        )
        self._run_sql(sql)
        return {'database': clean_db, 'user': clean_user, 'host': host, 'status': 'active'}

    def drop_database_and_user(self, db_name: str, db_user: str, host: str = 'localhost') -> dict[str, Any]:
        clean_db = validate_db_identifier(db_name)
        clean_user = validate_db_identifier(db_user)
        if host not in ('localhost', '127.0.0.1'):
            raise AdapterError('مضيف قاعدة البيانات المسموح محلي فقط')
        sql = (
            f"DROP DATABASE IF EXISTS `{clean_db}`;\n"
            f"DROP USER IF EXISTS '{clean_user}'@'{host}';\n"
            "FLUSH PRIVILEGES;\n"
        )
        self._run_sql(sql)
        return {'database': clean_db, 'user': clean_user, 'status': 'deleted'}

    def dump_database(self, db_name: str, output_file: str) -> dict[str, Any]:
        clean_db = validate_db_identifier(db_name)
        if any(ch in output_file for ch in ('\n', '\r', '\x00', ';')):
            raise AdapterError('مسار التصدير غير صالح')
        res = self.runner.run([self.dump_bin, '--single-transaction', f'--result-file={output_file}', clean_db])
        if res.returncode != 0:
            raise AdapterError(f'فشل تصدير قاعدة البيانات: {res.stderr or res.returncode}')
        return {'database': clean_db, 'output_file': output_file, 'status': 'dumped'}
