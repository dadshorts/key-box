"""Key Box: a local secrets vault for one Windows 11 PC."""

import os

__version__ = "1.3.0"

# Each of these, set in the terminal that starts Key Box, makes Windows' TLS
# library or the window toolkit load files of the caller's choosing into this
# process, which holds the keys. `python -I` doesn't cover them. They go before
# anything here can read them; `run` hands them on to the approved command.
SET_ASIDE = {name: os.environ.pop(name) for name in list(os.environ)
             if name.upper().startswith(("OPENSSL_", "TCL", "TK_LIBRARY"))}
