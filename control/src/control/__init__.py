"""Local control plane for managing remote Codespace containers."""

import truststore

# Use the OS trust store so macOS corporate/custom CAs work with HTTPS requests.
truststore.inject_into_ssl()
