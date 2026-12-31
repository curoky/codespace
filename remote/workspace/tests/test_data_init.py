"""Check that Workspace Home files leave room for data-init's persistent links."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

_ROOTFS = Path(__file__).resolve().parents[1] / "rootfs"
_IMAGE_HOME = _ROOTFS / "home/x"
_DATA_INIT = _ROOTFS / "etc/s6/s6-rc.d/init/data-init/run.sh"


def test_data_init_links_do_not_conflict_with_rootfs(tmp_path: Path) -> None:
    # Record the links without writing to the runtime /data mount or to Home.
    result = subprocess.run(
        [
            "bash",
            "-c",
            r"""
mkdir() { :; }
ln() { printf '%s\0' "${@: -1}"; }
source "$1"
""",
            "bash",
            str(_DATA_INIT),
        ],
        env={**os.environ, "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    links = result.stdout.split("\0")[:-1]
    assert links, "data-init did not attempt to create any Home links"
    assert _IMAGE_HOME.is_dir() and not _IMAGE_HOME.is_symlink()

    for link in links:
        relative = Path(link).relative_to(tmp_path)
        parent = _IMAGE_HOME
        for part in relative.parts[:-1]:
            parent /= part
            assert not parent.is_symlink() and (not parent.exists() or parent.is_dir()), (
                f"rootfs parent {parent} blocks the persistent Home link {relative}"
            )

        image_path = _IMAGE_HOME / relative
        assert not image_path.is_symlink() and not image_path.exists(), (
            f"rootfs already occupies persistent Home link {image_path}"
        )
