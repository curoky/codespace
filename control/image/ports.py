"""Print the Mac loopback ports for this private image."""

from control.shared.config import DYNAMIC_PORTS, WEB_PORT, load_config

config = load_config()
for port in sorted({WEB_PORT, *config.all_fixed_ports()} - set(DYNAMIC_PORTS)):
    print(port)
print(f"{DYNAMIC_PORTS.start}-{DYNAMIC_PORTS.stop - 1}")
