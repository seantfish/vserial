import os
import select
import subprocess
import sys
import textwrap
import threading
import time

import pytest

if os.name != 'posix':
    pytest.skip('these tests require POSIX pseudo-terminals', allow_module_level=True)

from vserial import VirtualSerialDevice

# Every byte value, including the ones a cooked tty would rewrite or act on:
# CR, LF, ^C, ^D, ^Z, ^\, DEL.
ALL_BYTES = bytes(range(256))


class Collector:
    """Callback that accumulates received bytes and lets tests wait on them."""

    def __init__(self):
        self.data = b''
        self._cond = threading.Condition()

    def __call__(self, chunk):
        with self._cond:
            self.data += chunk
            self._cond.notify_all()

    def wait_for(self, length, timeout=5):
        with self._cond:
            self._cond.wait_for(lambda: len(self.data) >= length, timeout)
            return self.data


def open_slave(device):
    return os.open(device.port, os.O_RDWR | os.O_NOCTTY)


def read_exactly(fd, length, timeout=5):
    deadline = time.monotonic() + timeout
    buf = b''
    while len(buf) < length:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            break
        buf += os.read(fd, length - len(buf))
    return buf


def open_fd_count():
    return len(os.listdir('/proc/self/fd' if os.path.isdir('/proc/self/fd') else '/dev/fd'))


@pytest.fixture
def collector():
    return Collector()


@pytest.fixture
def device(collector):
    dev = VirtualSerialDevice(callback=collector)
    dev.open()
    yield dev
    dev.close()


def test_slave_write_reaches_callback(device, collector):
    fd = open_slave(device)
    try:
        os.write(fd, b'hello')
        assert collector.wait_for(5) == b'hello'
    finally:
        os.close(fd)


def test_data_from_slave_is_unaltered(device, collector):
    fd = open_slave(device)
    try:
        os.write(fd, ALL_BYTES)
        assert collector.wait_for(len(ALL_BYTES)) == ALL_BYTES
    finally:
        os.close(fd)


def test_data_to_slave_is_unaltered(device):
    fd = open_slave(device)
    try:
        device.send(ALL_BYTES)
        assert read_exactly(fd, len(ALL_BYTES)) == ALL_BYTES
    finally:
        os.close(fd)


def test_sent_data_is_not_echoed_to_callback(device, collector):
    fd = open_slave(device)
    try:
        device.send(b'hello\n')
        assert read_exactly(fd, 6) == b'hello\n'
        time.sleep(0.3)
        assert collector.data == b''
    finally:
        os.close(fd)


def test_reader_does_not_busy_wait(device):
    start = time.process_time()
    time.sleep(1)
    cpu = time.process_time() - start
    # A spinning reader thread would use close to 1s of CPU.
    assert cpu < 0.25


def test_enter_returns_device(collector):
    dev = VirtualSerialDevice(callback=collector)
    with dev as bound:
        assert bound is dev
        assert os.path.islink(bound.port)


def test_close_removes_port_and_tmpdir(collector):
    dev = VirtualSerialDevice(callback=collector)
    dev.open()
    port = dev.port
    assert os.path.islink(port)
    dev.close()
    assert not os.path.lexists(port)
    assert not os.path.exists(port.parent)


def test_close_is_idempotent(collector):
    dev = VirtualSerialDevice(callback=collector)
    dev.open()
    dev.close()
    dev.close()


def test_close_releases_file_descriptors(collector):
    # Warm up so one-time allocations do not count.
    with VirtualSerialDevice(callback=collector):
        pass
    before = open_fd_count()
    for _ in range(20):
        dev = VirtualSerialDevice(callback=collector)
        dev.open()
        dev.close()
    assert open_fd_count() == before


@pytest.mark.parametrize('explicit_port', [False, True])
def test_device_can_be_reopened(collector, tmp_path, explicit_port):
    port = tmp_path / 'tty' if explicit_port else None
    dev = VirtualSerialDevice(port=port, callback=collector)
    for i in range(3):
        dev.open()
        fd = open_slave(dev)
        try:
            payload = f'round{i}'.encode()
            before = len(collector.data)
            os.write(fd, payload)
            assert collector.wait_for(before + len(payload))[before:] == payload
        finally:
            os.close(fd)
            dev.close()
        assert not os.path.lexists(dev.port)


def test_open_twice_raises(device):
    with pytest.raises(RuntimeError):
        device.open()


def test_send_when_closed_raises(collector):
    dev = VirtualSerialDevice(callback=collector)
    with pytest.raises(RuntimeError):
        dev.send(b'x')


def test_close_from_callback(tmp_path):
    dev = VirtualSerialDevice(port=tmp_path / 'tty', callback=lambda data: dev.close())
    dev.open()
    fd = open_slave(dev)
    try:
        os.write(fd, b'x')
        deadline = time.monotonic() + 5
        while os.path.lexists(dev.port) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not os.path.lexists(dev.port)
    finally:
        os.close(fd)


def test_refuses_to_replace_regular_file(tmp_path, collector):
    path = tmp_path / 'not-a-link'
    path.write_text('keep me')
    dev = VirtualSerialDevice(port=path, callback=collector)
    before = open_fd_count()
    with pytest.raises(FileExistsError):
        dev.open()
    assert path.read_text() == 'keep me'
    assert open_fd_count() == before


def test_interpreter_exits_without_close():
    script = textwrap.dedent('''
        import vserial
        dev = vserial.VirtualSerialDevice(callback=lambda data: None)
        dev.open()
    ''')
    result = subprocess.run(
        [sys.executable, '-c', script], timeout=15, capture_output=True)
    assert result.returncode == 0, result.stderr
