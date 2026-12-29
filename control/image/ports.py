"""Print every declared Mac loopback port for this private image."""

from control.shared.config import WEB_PORT, load_config

ports = {WEB_PORT}
for placement in load_config().port_plan.values():
    ports.update(entry.local for entry in placement.endpoints.values())
for port in sorted(ports):
    print(port)
