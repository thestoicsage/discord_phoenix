"""Quiet launcher wrapper for the runtime-only Phoenix access helper."""

import ctypes
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from phoenix_runtime import main
    raise SystemExit(main())
except SystemExit:
    raise
except Exception:
    ctypes.windll.user32.MessageBoxW(
        None,
        traceback.format_exc(),
        "Discord Canary runtime helper",
        0x10)
    raise SystemExit(1)
