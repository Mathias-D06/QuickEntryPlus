"""The macOS and Linux versions of what is Windows-only elsewhere (PORTING.md).

Windows never uses this package: each Windows code path stays where it was and, off Windows
only, hands over to `native` here. Until the Mac version exists, macOS gets the Linux module,
which only has to import there.
"""

from __future__ import annotations

import sys

__all__ = ["native"]
if sys.platform == "win32":
    native = None
else:
    from . import linux as native
