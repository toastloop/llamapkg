# SPDX-FileCopyrightText: 2026 toastloop
# SPDX-License-Identifier: MIT

"""Entry point for `python3 -m llamapkg`."""

import sys

from llamapkg.cli import main

if __name__ == "__main__":
    sys.exit(main())
