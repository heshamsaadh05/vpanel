"""Real SSL/TLS provisioning adapter (Certbot / Let's Encrypt ACME + custom PEM installation)."""
from pathlib import Path
from typing import Any

from .base import AdapterError, CommandRunner, atomic_write_text, validate_domain


class CertbotSslAdapter:
    """Issues Let's Encrypt certificates via certbot webroot and installs custom PEM files for Nginx."""

    def __init__(
        self,
        runner: CommandRunner,
        cert_root: Path = Path('/etc/vpanel/ssl'),
        letsencrypt_live: Path = Path('/etc/letsencrypt/live'),
        certbot_bin: str = 'certbot',
    ):
        self.runner = runner
        self.cert_root = cert_root
        self.letsencrypt_live = letsencrypt_live
        self.certbot_bin = certbot_bin

    def issue_letsencrypt(self, domain: str, webroot: Path, email: str) -> dict[str, Any]:
        dom = validate_domain(domain)
        if not email or '@' not in email or any(c in email for c in ('\n', '\r', ' ', ';')):
            raise AdapterError('بريد Let\'s Encrypt غير صالح')
        argv = [
            self.certbot_bin, 'certonly', '--webroot',
            '-w', webroot.as_posix(),
            '-d', dom,
            '--non-interactive', '--agree-tos',
            '--email', email,
            '--keep-until-expiring',
        ]
        res = self.runner.run(argv)
        if res.returncode != 0:
            raise AdapterError(f'فشل إصدار شهادة Let\'s Encrypt لـ {dom}: {res.stderr or res.returncode}')
        live_dir = self.letsencrypt_live / dom
        return {
            'domain': dom,
            'cert_path': (live_dir / 'fullchain.pem').as_posix(),
            'key_path': (live_dir / 'privkey.pem').as_posix(),
            'issuer': "Let's Encrypt",
            'status': 'active',
        }

    def install_pem(self, domain: str, cert_pem: str, key_pem: str) -> dict[str, Any]:
        dom = validate_domain(domain)
        if 'BEGIN CERTIFICATE' not in cert_pem or 'BEGIN ' not in key_pem:
            raise AdapterError('محتوى شهادة PEM أو المفتاح الخاص غير صالح')
        target_dir = self.cert_root / dom
        cert_path = target_dir / 'fullchain.pem'
        key_path = target_dir / 'privkey.pem'
        atomic_write_text(cert_path, cert_pem.strip() + '\n', mode=0o644)
        atomic_write_text(key_path, key_pem.strip() + '\n', mode=0o600)
        return {
            'domain': dom,
            'cert_path': cert_path.as_posix(),
            'key_path': key_path.as_posix(),
            'issuer': 'Installed PEM',
            'status': 'active',
        }

    def renew_all(self) -> dict[str, Any]:
        res = self.runner.run([self.certbot_bin, 'renew', '--quiet', '--deploy-hook', 'systemctl reload nginx'])
        if res.returncode != 0:
            raise AdapterError(f'فشل تجديد شهادات SSL: {res.stderr or res.returncode}')
        return {'status': 'renewed', 'stdout': res.stdout}
