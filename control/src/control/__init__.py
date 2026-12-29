"""Local control plane for managing remote Codespace containers."""

import truststore

# Use the OS trust store for corporate/custom CAs with HTTPS requests.
truststore.inject_into_ssl()
