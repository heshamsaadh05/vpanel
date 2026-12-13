#!/usr/bin/env python3
"""Run ResellerCenter's PHP/Guzzle client against a disposable Madar instance."""

import argparse
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request


PROJECT = pathlib.Path(__file__).resolve().parents[1]
PANEL_ROOT = PROJECT.parent
PHP_DRIVER = PROJECT / 'tests' / 'resellercenter_madar_smoke.php'


def find_php(override):
    if override:
        candidate = pathlib.Path(override)
    elif os.environ.get('MADAR_PHP_BIN'):
        candidate = pathlib.Path(os.environ['MADAR_PHP_BIN'])
    else:
        executable = shutil.which('php')
        candidate = pathlib.Path(executable) if executable else pathlib.Path(
            'C:/laragon/bin/php/php-8.3.30-Win32-vs16-x64/php.exe'
        )
    if not candidate.is_file():
        raise SystemExit('PHP CLI not found. Pass --php <path> or set MADAR_PHP_BIN.')
    return candidate.resolve()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--php', help='PHP CLI executable, if it is not available as php on PATH')
    args = parser.parse_args()
    php = find_php(args.php)

    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix='madar-reseller-smoke-') as state:
        environment = os.environ.copy()
        environment['MADAR_STATE'] = state
        process = subprocess.Popen(
            [sys.executable, '-m', 'uvicorn', 'panel.app:app',
             '--host', '127.0.0.1', '--port', str(port)],
            cwd=PROJECT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            endpoint = f'http://127.0.0.1:{port}'
            for _ in range(80):
                if process.poll() is not None:
                    raise SystemExit('Disposable Madar server exited during startup.')
                try:
                    with urllib.request.urlopen(endpoint + '/health', timeout=1) as response:
                        if response.status == 200:
                            break
                except Exception:
                    time.sleep(0.25)
            else:
                raise SystemExit('Disposable Madar server did not become ready.')

            environment['MADAR_BASE_URL'] = endpoint
            environment['MADAR_INTEGRATION_KEY'] = (pathlib.Path(state) / 'integration.key').read_text()
            result = subprocess.run(
                [str(php), str(PHP_DRIVER)],
                cwd=PANEL_ROOT,
                env=environment,
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
            if result.stdout:
                print(result.stdout, end='')
            if result.stderr:
                print(result.stderr, file=sys.stderr, end='')
            raise SystemExit(result.returncode)
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == '__main__':
    main()
