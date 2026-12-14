import importlib.util
import os
import sys
import time
from pathlib import Path

import pytest

if not sys.platform.startswith('linux'):
    pytest.skip('vserial is only supported on Linux', allow_module_level=True)

EXAMPLES = Path(__file__).resolve().parent.parent / 'examples'


def load_example(name):
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_basic_usage_example(tmp_path, capsys):
    basic_usage = load_example('basic_usage')
    mock = basic_usage.Mock(name='mock', directory=tmp_path)
    mock.start()
    try:
        assert os.path.islink(tmp_path / 'mock')

        # The example's callback prints whatever the device receives.
        fd = os.open(tmp_path / 'mock', os.O_RDWR | os.O_NOCTTY)
        try:
            os.write(fd, b'ping')
        finally:
            os.close(fd)

        out = ''
        deadline = time.monotonic() + 5
        while "b'ping'" not in out and time.monotonic() < deadline:
            time.sleep(0.01)
            out += capsys.readouterr().out
        assert "b'ping'" in out
    finally:
        mock.close()

    assert not os.path.lexists(tmp_path / 'mock')
