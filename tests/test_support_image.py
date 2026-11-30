"""Support image maintenance contract."""

# ruff: noqa: S603

import os
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SUPPORT = _ROOT / "platform/container/services/support"


def test_support_pulls_workspace_resource_image_through_host_socket(tmp_path: Path) -> None:
    script = _SUPPORT / "rootfs/opt/support/pull-images.sh"

    calls = tmp_path / "curl-calls"
    curl = tmp_path / "curl"
    curl.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\n\' "$*" >>"$CURL_CALLS"\n'
        'printf \'{"images":["sha256:test"]}\\n\'\n'
    )
    curl.chmod(0o755)

    subprocess.run(
        [script],
        check=True,
        env={
            **os.environ,
            "CURL_CALLS": str(calls),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
        },
    )

    requests = calls.read_text().splitlines()
    assert all("--unix-socket /run/podman/podman.sock" in request for request in requests)
    assert any(
        "reference=ghcr.io/curoky/codespace:workspace-resource" in request for request in requests
    )
