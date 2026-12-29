import os
import sys

if os.name == "posix":
    from vserial.vserial_posix import VirtualSerialDevice
elif sys.platform.startswith("win"):
    from vserial.vserial_win import VirtualSerialDevice
else:
    raise ImportError(f"vserial does not support platform {sys.platform!r}")
