"""BIND DNS zone management adapter with syntax check and rollback."""
import re
from pathlib import Path
from typing import Any

from .base import AdapterError, CommandRunner, atomic_write_text, restore_text, validate_domain, validate_ipv4

RECORD_TYPES = frozenset({'A', 'AAAA', 'CNAME', 'MX', 'TXT', 'NS'})
HOST_LABEL_RE = re.compile(r'^(?:@|\*|(?:[a-zA-Z0-9_-]{1,63}\.)*[a-zA-Z0-9_-]{1,63})$')


class BindDnsAdapter:
    """Renders deterministic DNS zone files, validates via named-checkzone, and reloads BIND."""

    def __init__(self, runner: CommandRunner, zone_dir: Path = Path('/var/named'), ns1: str = 'ns1.madar.local'):
        self.runner = runner
        self.zone_dir = zone_dir
        self.ns1 = ns1

    def render_zone(
        self,
        domain: str,
        serial: int,
        records: list[dict[str, Any]],
        default_ip: str | None = None,
    ) -> str:
        dom = validate_domain(domain)
        lines = [
            f'$TTL 3600',
            f'@ IN SOA {self.ns1}. hostmaster.{dom}. (',
            f'    {int(serial)} ; serial',
            '    3600 ; refresh',
            '    900 ; retry',
            '    1209600 ; expire',
            '    300 ; minimum',
            ')',
            f'@ IN NS {self.ns1}.',
        ]
        if default_ip is not None:
            lines.append(f'@ IN A {validate_ipv4(default_ip)}')

        for rec in records:
            rtype = str(rec.get('type', '')).upper()
            name = str(rec.get('name', '@')).strip()
            value = str(rec.get('value', '')).strip()
            ttl = int(rec.get('ttl', 3600))
            if rtype not in RECORD_TYPES:
                raise AdapterError(f'نوع سجل DNS غير مدعوم: {rtype}')
            if not HOST_LABEL_RE.fullmatch(name):
                raise AdapterError(f'اسم سجل DNS غير صالح: {name!r}')
            if any(ch in value for ch in ('\n', '\r')) or (rtype != 'TXT' and ';' in value):
                raise AdapterError(f'قيمة سجل DNS غير صالحة: {value!r}')
            if rtype == 'A':
                validate_ipv4(value)
            if rtype == 'MX':
                prio = int(rec.get('priority', 10))
                lines.append(f'{name} {ttl} IN MX {prio} {value}')
            elif rtype == 'TXT':
                escaped = value.replace('"', '\\"')
                lines.append(f'{name} {ttl} IN TXT "{escaped}"')
            else:
                lines.append(f'{name} {ttl} IN {rtype} {value}')
        return '\n'.join(lines) + '\n'

    def apply_zone(
        self,
        domain: str,
        serial: int,
        records: list[dict[str, Any]],
        default_ip: str | None = None,
    ) -> dict[str, Any]:
        dom = validate_domain(domain)
        zone_path = self.zone_dir / f'{dom}.db'
        content = self.render_zone(dom, serial, records, default_ip=default_ip)
        previous = atomic_write_text(zone_path, content)
        try:
            check = self.runner.run(['named-checkzone', dom, zone_path.as_posix()])
            if check.returncode != 0:
                raise AdapterError(check.stderr or 'named-checkzone failed')
            reload_res = self.runner.run(['rndc', 'reload', dom])
            if reload_res.returncode != 0:
                raise AdapterError(reload_res.stderr or 'rndc reload failed')
        except Exception as error:
            restore_text(zone_path, previous)
            raise AdapterError(f'تم التراجع عن ملف المنطقة بعد فشل التحقق أو التحميل: {error}') from error

        return {'domain': dom, 'serial': int(serial), 'zone_path': zone_path.as_posix(), 'status': 'active'}
