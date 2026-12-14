#!/usr/bin/env python3

import os
import pty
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
        if port is None:
            self.__tmpdir = tempfile.mkdtemp(prefix='vserial-')
            port = os.path.join(self.__tmpdir, 'vserial')
        self.__port = Path(port)

        self._logger = logging.getLogger(__name__)

        if callback is not None:
            self._callback = callback
        else:
            self._callback = self._echo
        self._running = True
        self._reader = Thread(target=self._read, daemon=False)

    def __enter__(self):
        self.open()

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def open(self):
        self._create_vserial()
        self._reader.start()
        self._logger.debug(f'[VSD] Attached to virtual serial device at {self.__port}')

    def close(self):
        self._running = False
        self._reader.join(timeout=1)
        self._cleanup_vserial()
        if self.__tmpdir is not None:
            shutil.rmtree(self.__tmpdir, ignore_errors=True)
            self.__tmpdir = None
        self._logger.debug(f'[VSD] Detached virtual serial device at {self.__port}')

    def send(self, data):
        os.write(self.__master_fd, data)

    @property
    def port(self):
        return self.__port

    def _create_vserial(self):
        self._check_port_path()
        self.__master_fd, self.__slave_fd = pty.openpty()
        slave_name = os.ttyname(self.__slave_fd)
        self._cleanup_vserial()
        os.symlink(slave_name, self.__port)

        fl = fcntl.fcntl(self.__master_fd, fcntl.F_GETFL)
        fcntl.fcntl(self.__master_fd, fcntl.F_SETFL, fl | os.O_NONBLOCK)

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

    def _read(self):
        while self._running:
            try:
                data = os.read(self.__master_fd, 1024)
                self._logger.debug(f'[VSD] VSD at {self.__port} read: {data}')
                if data:
                    self._callback(data)
            except BlockingIOError:
                continue
            except OSError:
                break

def main():
    vsd = VirtualSerialDevice()
    vsd.open()
    try:
        while True:
            pass
    except KeyboardInterrupt:
        pass
    finally:
        vsd.close()

if __name__ == "__main__":
    main()
