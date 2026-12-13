"""Reconciler bridging jobs_queue.WorkerRunner with P0-B Linux service adapters."""
from typing import Any

from .accounts import UnixAccountAdapter
from .databases import MariaDbAdapter
from .dns import BindDnsAdapter
from .web import NginxPhpFpmAdapter


def register_linux_handlers(
    runner: Any,
    accounts: UnixAccountAdapter,
    web: NginxPhpFpmAdapter,
    dns: BindDnsAdapter,
    databases: MariaDbAdapter,
) -> None:
    """Register Linux provisioning and state.reconcile handlers on a WorkerRunner."""

    def handle_account_provision(job: dict[str, Any]) -> dict[str, Any]:
        payload = job['payload']
        observed = accounts.provision(
            username=payload['username'],
            disk_mb=int(payload['disk_mb']),
            shell=payload.get('shell', '/sbin/nologin'),
        )
        return {'result': observed, 'observed_state': observed}

    def rollback_account_provision(job: dict[str, Any], _error: Exception) -> None:
        username = job['payload'].get('username')
        if username:
            accounts.deprovision(username, remove_home=False)

    def handle_vhost_apply(job: dict[str, Any]) -> dict[str, Any]:
        payload = job['payload']
        res = web.apply_vhost(
            domain=payload['domain'],
            username=payload['username'],
            php_version=payload.get('php_version', '8.2'),
            max_children=int(payload.get('max_children', 8)),
            ssl_cert=payload.get('ssl_cert'),
            ssl_key=payload.get('ssl_key'),
        )
        return {'result': res, 'observed_state': {'domain': res['domain'], 'php_version': res['php_version'], 'status': 'active'}}

    def handle_dns_apply(job: dict[str, Any]) -> dict[str, Any]:
        payload = job['payload']
        res = dns.apply_zone(
            domain=payload['domain'],
            serial=int(payload['serial']),
            records=payload.get('records', []),
            default_ip=payload.get('default_ip'),
        )
        return {'result': res, 'observed_state': {'domain': res['domain'], 'serial': res['serial'], 'status': 'active'}}

    def handle_db_create(job: dict[str, Any]) -> dict[str, Any]:
        payload = job['payload']
        res = databases.create_database_and_user(
            db_name=payload['db_name'],
            db_user=payload['db_user'],
            password=payload['password'],
            host=payload.get('host', 'localhost'),
        )
        return {'result': res, 'observed_state': res}

    def handle_reconcile(job: dict[str, Any]) -> dict[str, Any]:
        payload = job['payload']
        rtype = payload.get('resource_type')
        desired = payload.get('desired', {})
        if rtype == 'vhost':
            res = web.apply_vhost(
                domain=desired['domain'],
                username=desired['username'],
                php_version=desired.get('php_version', '8.2'),
            )
            return {'result': res, 'observed_state': desired}
        if rtype == 'dns':
            res = dns.apply_zone(
                domain=desired['domain'],
                serial=int(desired.get('serial', 1)),
                records=desired.get('records', []),
                default_ip=desired.get('default_ip'),
            )
            return {'result': res, 'observed_state': desired}
        raise ValueError(f'Unsupported Linux resource_type for reconcile: {rtype}')

    runner.register('linux.account_provision', handle_account_provision, rollback=rollback_account_provision)
    runner.register('linux.vhost_apply', handle_vhost_apply)
    runner.register('linux.dns_apply', handle_dns_apply)
    runner.register('linux.db_create', handle_db_create)
    runner.register('state.reconcile', handle_reconcile)
