"""Shared fixtures for the Codespace control plane."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from control.config import Config


@pytest.fixture(scope="session")
def workspace_agent_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    agent = Path(__file__).resolve().parents[2] / "remote/workspace/agent"
    output = tmp_path_factory.mktemp("workspace-binaries")
    binary = output / "workspace-agent"
    subprocess.run(  # noqa: S603
        ["go", "build", "-mod=readonly", "-trimpath", "-o", str(binary), "."],  # noqa: S607
        cwd=agent,
        env={**os.environ, "CGO_ENABLED": "0"},
        check=True,
        capture_output=True,
        text=True,
    )
    return binary


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch) -> Config:
    from control import plane as control_module
    from control.config import Config

    monkeypatch.setattr(
        control_module, "load_tokens", lambda: {"github": "test-token", "gitlab": "test-token"}
    )
    return Config.model_validate(
        {
            "hosts": {
                "home": {
                    "forward_environment": ["HTTP_PROXY"],
                    "container": {"platform": "linux/arm64"},
                },
                "office": {},
            },
            "project_defaults": {
                "toolpack_image": "ghcr.io/curoky/codespace:workspace-toolpack",
                "container": {
                    "image": "ghcr.io/curoky/codespace:workspace-debian13",
                    "pull_policy": "always",
                    "network_mode": "bridge",
                    "cap_add": ["NET_RAW", "SYS_ADMIN"],
                    "security_opt": ["disable", "seccomp=unconfined"],
                    "pids_limit": -1,
                    "ulimits": {"memlock": {"soft": -1, "hard": -1}},
                    "secrets": [
                        {
                            "source": "codespace_workspace_key",
                            "uid": "5230",
                            "gid": "5230",
                            "mode": 0o400,
                        }
                    ],
                    "volumes": [
                        "/etc/krb5.conf:/etc/krb5.conf:ro",
                        "${RESOURCE_DATA}/workspace:/workspace",
                        "${RESOURCE_DATA}/control:/run/codespace-control",
                        "${RESOURCE_DATA}/cache/.vscode-server/cli:/home/x/.vscode-server/cli",
                    ],
                },
            },
            "projects": {
                "codespace": {
                    "description": "Personal development platform",
                    "source": [
                        {
                            "type": "github",
                            "repository": "curoky/codespace",
                        }
                    ],
                    "hosts": ["home"],
                },
                "service-api": {
                    "source": [
                        {
                            "type": "gitlab",
                            "repository": "group/service-api",
                        }
                    ],
                    "hosts": ["office"],
                    "container": {"image": "registry.example.com/workspace-api:latest"},
                },
                "scratch": {
                    "source": [],
                    "hosts": ["home"],
                },
                "personal": {
                    "source": [
                        {
                            "type": "git",
                            "url": "git@github.com:curoky/codespace.git",
                        }
                    ],
                    "hosts": ["home"],
                },
            },
            "services": {
                "support": {
                    "hosts": ["home"],
                    "container": {
                        "image": "ghcr.io/curoky/codespace:service-image-maintenance",
                        "restart": "unless-stopped",
                    },
                },
                "vllm": {
                    "hosts": ["office"],
                    "container": {
                        "image": "ghcr.io/curoky/codespace:service-vllm",
                        "restart": "unless-stopped",
                        "ipc": "host",
                        "devices": ["nvidia.com/gpu=all"],
                        "volumes": [
                            "${RESOURCE_DATA}:/home/x/.cache/huggingface",
                        ],
                    },
                },
            },
            "secrets": {"codespace_workspace_key": "test-key"},
        }
    )
