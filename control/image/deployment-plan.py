"""Validate the Control image and print its Mac loopback port publications."""

import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from control.shared.config import DYNAMIC_PORTS, WEB_PORT, load_config
from control.web.credentials import load_store, load_tokens

config = load_config()
if providers := config.required_providers():
    load_tokens(providers)
else:
    load_store()

# The Mac preflight supplies the exact mounted files and runs as the eventual service user.
if sys.argv[1:]:
    for name in sys.argv[1:]:
        with Path(name).open("rb"):
            pass
    for name in ("workspaces", "known_hosts.d"):
        with NamedTemporaryFile(dir=Path.home() / ".ssh/codespace" / name, prefix=".control-"):
            pass

for port in sorted({WEB_PORT, *config.all_fixed_ports()} - set(DYNAMIC_PORTS)):
    print(port)
print(f"{DYNAMIC_PORTS.start}-{DYNAMIC_PORTS.stop - 1}")
