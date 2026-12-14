#!/usr/bin/env python3

import os
import pty
import select
import threading
import time
import tty
from pathlib import Path
from threading import Thread
import fcntl
import logging
import shutil
import tempfile

class VirtualSerialDevice:
    def __init__(
            self, 
            port: str | None = None,
            callback = None):
        # Without an explicit port, use a private temp directory per instance
        # so concurrent instances do not collide.
        self.__tmpdir = None
        self.__master_fd = None
        self.__slave_fd = None
        self.__stop = None
        self._reader = None
        if port is None:
            self.__tmpdir = tempfile.mkdtemp(prefix='vserial-')
            port = os.path.join(self.__tmpdir, 'vserial')
        self.__port = Path(port)

        self._logger = logging.getLogger(__name__)

        if callback is not None:
            self._callback = callback
        else:
            self._callback = self._echo
    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def open(self):
        if self.__master_fd is not None:
            raise RuntimeError(f'{self.__port} is already open')
        if self.__tmpdir is not None:
            # close() removes the temporary directory, so recreate it to
            # keep the same port path when the device is reopened.
            os.makedirs(self.__tmpdir, mode=0o700, exist_ok=True)
        self._create_vserial()
        self.__stop = threading.Event()
        # Daemon thread: a missed close() must not keep the interpreter alive.
        self._reader = Thread(
            target=self._read,
            args=(self.__master_fd, self.__stop),
            daemon=True)
        self._reader.start()
        self._logger.debug(f'[VSD] Attached to virtual serial device at {self.__port}')

    def close(self):
        if self.__master_fd is not None:
            self.__stop.set()
            # close() may be called from the callback, i.e. on the reader thread.
            if self._reader is not threading.current_thread():
                self._reader.join(timeout=1)
            try:
                self._cleanup_vserial()
            finally:
                os.close(self.__master_fd)
                os.close(self.__slave_fd)
                self.__master_fd = None
                self.__slave_fd = None
                self._reader = None
        if self.__tmpdir is not None:
            shutil.rmtree(self.__tmpdir, ignore_errors=True)
        self._logger.debug(f'[VSD] Detached virtual serial device at {self.__port}')

    def send(self, data):
        if self.__master_fd is None:
            raise RuntimeError('device is not open')
        os.write(self.__master_fd, data)

    @property
    def port(self):
        return self.__port

    def _create_vserial(self):
        self._check_port_path()
        master_fd, slave_fd = pty.openpty()
        try:
            # Raw mode: no echo, no CR/LF translation, no signal characters,
            # so bytes pass through unchanged in both directions.
            tty.setraw(slave_fd)
            slave_name = os.ttyname(slave_fd)
            self._cleanup_vserial()
            os.symlink(slave_name, self.__port)

            fl = fcntl.fcntl(master_fd, fcntl.F_GETFL)
            fcntl.fcntl(master_fd, fcntl.F_SETFL, fl | os.O_NONBLOCK)
        except BaseException:
            os.close(master_fd)
            os.close(slave_fd)
            raise
        self.__master_fd, self.__slave_fd = master_fd, slave_fd

    def _cleanup_vserial(self):
        self._check_port_path()
        if os.path.islink(self.__port):
            os.remove(self.__port)
    def _check_port_path(self):
        if os.path.lexists(self.__port) and not os.path.islink(self.__port):
            raise FileExistsError(
                f'{self.__port} exists and is not a symlink; refusing to remove it')

    def _echo(self, data):
        print(data)

    def _read(self, fd, stop):
        while not stop.is_set():
            try:
                # Sleep until data arrives; the timeout bounds how long
                # close() waits for this thread to notice the stop event.
                ready, _, _ = select.select([fd], [], [], 0.1)
                if not ready:
                    continue
                data = os.read(fd, 1024)
                self._logger.debug(f'[VSD] VSD at {self.__port} read: {data}')
                if data:
                    self._callback(data)
            except BlockingIOError:
                continue
            except (OSError, ValueError):
                break

def main():
    vsd = VirtualSerialDevice()
    vsd.open()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        vsd.close()

if __name__ == "__main__":
    main()
