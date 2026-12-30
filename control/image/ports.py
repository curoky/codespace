"""Validate boot inputs and print every declared Mac loopback port."""

from control.shared.config import WEB_PORT, load_config
from control.web.credentials import load_tokens

config = load_config()
load_tokens(config.required_providers())
ports = {WEB_PORT}
for placement in config.placements.values():
    ports.update(entry.local for entry in placement.endpoints.values())
for port in sorted(ports):
    print(port)
