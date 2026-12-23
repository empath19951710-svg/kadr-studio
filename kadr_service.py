"""Сторож «Кадра».

Держит app.py запущенным независимо от чатов и конвейера: запускает сервер, если порт
свободен, перезапускает его после падения (с нарастающей паузой) и после зависания,
когда /api/health перестаёт отвечать. Если на порту уже работает другой экземпляр,
сторож только наблюдает за ним и подхватывает работу, когда тот завершится.
Запускается планировщиком Windows (Install-KadrService.ps1) через pythonw.exe.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
LOG_LIMIT = 2 * 1024 * 1024
HANG_LIMIT = 5          # подряд неудачных проверок живого процесса до перезапуска
CHECK_HEALTHY = 15      # секунд между проверками, когда всё в порядке
CHECK_PROBLEM = 5
BACKOFF_MAX = 300
STABLE_UPTIME = 600


def rotate(path):
    try:
        if path.is_file() and path.stat().st_size > LOG_LIMIT:
            path.replace(path.with_suffix(path.suffix + '.1'))
    except OSError:
        pass


def log(path, message):
    rotate(path)
    stamp = datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    try:
        with path.open('a', encoding='utf-8') as stream:
            stream.write(f'{stamp} [{os.getpid()}] {message}\n')
    except OSError:
        pass


def health(port, timeout=8):
    try:
        with urlopen(f'http://127.0.0.1:{port}/api/health', timeout=timeout) as response:
            return json.load(response)
    except HTTPError as error:
        # Старая версия без /api/health: сервер жив, просто не знает этот адрес.
        return {'ok': True, 'legacy': True} if error.code == 404 else None
    except (URLError, OSError, ValueError):
        return None


def single_instance(path):
    if os.name != 'nt':
        import fcntl
        handle = path.open('a+')
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return None
        return handle
    import msvcrt
    handle = path.open('a+')
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def start(port, data):
    output = data / 'server.log'
    rotate(output)
    stream = output.open('ab')
    try:
        return subprocess.Popen([sys.executable, '-u', str(ROOT / 'app.py'), '--port', str(port), '--data', str(data)],
                                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    finally:
        stream.close()


def supervise(port, data):
    journal = data / 'service.log'
    lock = single_instance(data / 'service.lock')
    if lock is None:
        return 0  # сторож уже работает
    log(journal, f'сторож запущен: порт {port}, Python {sys.executable}')
    child = None
    started = 0.0
    failures = 0
    backoff = 5
    foreign = None
    while True:
        if child is not None and child.poll() is not None:
            code = child.returncode
            uptime = time.monotonic() - started
            child = None
            if uptime > STABLE_UPTIME:
                backoff = 5
            log(journal, f'«Кадр» завершился с кодом {code} через {uptime:.0f} с; перезапуск через {backoff} с')
            time.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)
            continue
        state = health(port)
        if state:
            failures = 0
            if child is None and foreign != state.get('pid', 'legacy'):
                foreign = state.get('pid', 'legacy')
                log(journal, f'на порту уже работает экземпляр «Кадра» (pid {foreign}); наблюдаю')
            time.sleep(CHECK_HEALTHY)
            continue
        failures += 1
        if child is None:
            foreign = None
            if failures >= 2:
                child = start(port, data)
                started = time.monotonic()
                failures = 0
                log(journal, f'запущен «Кадр» pid {child.pid}')
                time.sleep(10)
                continue
        elif failures >= HANG_LIMIT and time.monotonic() - started > 60:
            log(journal, f'«Кадр» pid {child.pid} не отвечает {failures} проверок подряд; перезапуск')
            child.kill()
            child.wait(30)
            failures = 0
            continue
        time.sleep(CHECK_PROBLEM)


def main():
    parser = argparse.ArgumentParser(description='Сторож «Кадра»')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--data', type=Path, default=ROOT / 'data')
    parser.add_argument('--status', action='store_true', help='Показать состояние и выйти')
    args = parser.parse_args()
    data = args.data.resolve()
    data.mkdir(parents=True, exist_ok=True)
    if args.status:
        state = health(args.port)
        print(json.dumps(state or {'ok': False}, ensure_ascii=False, indent=2))
        return 0 if state else 1
    return supervise(args.port, data)


if __name__ == '__main__':
    sys.exit(main())
