"""Validate the Mac share boundary without using real credentials or running Podman."""

from __future__ import annotations

import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

launcher = runpy.run_path(str(Path(__file__).resolve().parents[1] / "start-container.py"))
mount_plan = launcher["mount_plan"]


def test_one_writable_source_and_individual_inputs(tmp_path: Path) -> None:
    home = tmp_path / "home"
    ssh = home / ".ssh"
    ssh.mkdir(parents=True)
    (ssh / "config").write_text("Host cpu1\n")
    identity = ssh / "id_fixture"
    identity.write_text("fixture identity")
    dst = "/home/x/.ssh/id_fixture"
    mounts, files = mount_plan(home, {str(identity): dst})
    assert [value for value in mounts if value.endswith(",rw")] == [
        f"type=bind,src={ssh}/codespace,dst=/home/x/.ssh/codespace,rw"
    ]
    assert len([value for value in mounts if value.endswith(",ro")]) == 2
    assert files == ["/home/x/.ssh/config", dst]
    assert sorted(p.name for p in (ssh / "codespace").iterdir()) == ["known_hosts.d", "workspaces"]
    private = ssh / "codespace-client/private"
    private.parent.mkdir()
    private.write_text("fixture")
    with pytest.raises(ValueError, match="Host authentication input"):
        mount_plan(home, {str(private): dst})
    (ssh / "codespace/workspace_login_key_ed25519").write_text("fixture")
    with pytest.raises(ValueError, match="Mac-only"):
        mount_plan(home, {})


def test_repeat_recreate_uses_saved_mounts_and_candidate_image(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["start-container.py"])
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    (ssh / "config").touch()
    (ssh / "known_hosts").touch()
    settings = tmp_path / ".config/codespace/control-mounts.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"~/.ssh/known_hosts": "/home/x/.ssh/known_hosts"}))

    launches = []
    owner = ""

    def engine(*args: str) -> str:
        if args[0] == "image":
            return "fixture-image-id"
        if args[:2] == ("run", "--rm"):
            assert args[-2:] == ("/home/x/.ssh/config", "/home/x/.ssh/known_hosts")
            assert "fixture-image-id" in args and "--user=x" in args
            return "8003\n50010\n40000-40999"
        if args[0] == "ps":
            return owner
        if args[:2] == ("run", "-d"):
            launches.append(args)
        return ""

    main = launcher["main"]
    monkeypatch.setitem(main.__globals__, "podman", engine)
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: None)
    main()
    owner = "codespace-control true"
    main()
    assert len(launches) == 2 and launches[0] == launches[1]
    args = launches[0]
    assert args[-1] == "fixture-image-id" and "--read-only" in args and "--replace" in args
    assert {args[i + 1] for i, flag in enumerate(args) if flag == "-p"} == {
        "127.0.0.1:8003:8003/tcp",
        "127.0.0.1:50010:50010/tcp",
        "127.0.0.1:40000-40999:40000-40999/tcp",
    }
    owner = "codespace-control other"
    with pytest.raises(SystemExit):
        main()
    (ssh / "known_hosts").unlink()
    with pytest.raises(SystemExit):
        main()
    assert len(launches) == 2
