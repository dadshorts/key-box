"""Everything that touches the operating system sits behind the small
interfaces in `keybox.platform.base`, so the core and the CLI flows can be
tested on Linux with fakes (wall W9)."""

from __future__ import annotations

import sys

from keybox import errors
from keybox.platform.base import Platform


def get_platform() -> Platform:
    if sys.platform != "win32":
        raise errors.error(
            "Key Box runs on Windows 11 only.",
            "install and run it on the Windows PC.",
        )
    from keybox.platform.windows import WindowsPlatform

    return WindowsPlatform()
