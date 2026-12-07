"""Load checkout credentials without exposing plaintext on failures."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from control import credentials
from control.config import Config
from control.runtime import Runtime


@pytest.fixture
def secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "secrets.json"
    monkeypatch.setattr(credentials, "SECRETS_PATH", path)
    path.write_text(
        json.dumps(
            {
                "codespace_github_token": "fixture-github-token",
                "codespace_gitlab_token": "fixture-gitlab-token",
            }
        ),
        encoding="utf-8",
    )
    return path


def test_load_tokens_reads_canonical_keys(secrets: Path) -> None:
    del secrets
    assert credentials.load_tokens() == {
        "github": "fixture-github-token",
        "gitlab": "fixture-gitlab-token",
    }


def test_load_tokens_uses_checkout_independently_of_home_and_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_dir = Path(__file__).resolve().parents[2]
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    def read_text(path: Path, *, encoding: str) -> str:
        assert path == repo_dir / "tools/csecret/secrets.json"
        assert encoding == "utf-8"
        return '{"codespace_github_token": "github", "codespace_gitlab_token": "gitlab"}'

    monkeypatch.setattr(Path, "read_text", read_text)
    assert credentials.load_tokens() == {"github": "github", "gitlab": "gitlab"}


@pytest.mark.parametrize("token", ["", " \n", None, 123, ["private-data"], {"key": "private-data"}])
def test_invalid_credentials_do_not_expose_content(secrets: Path, token: object) -> None:
    secrets.write_text(json.dumps({"codespace_github_token": token}), encoding="utf-8")
    with pytest.raises(RuntimeError) as error:
        credentials.load_tokens()
    assert str(error.value) == (
        "cannot load github token from secrets.json key 'codespace_github_token'"
    )
    assert error.value.__cause__ is None
    assert "private-data" not in str(error.value)


@pytest.mark.parametrize("content", [b'{"private-data":', b'["private-data"]', b"null", b"\xff"])
def test_invalid_json_does_not_expose_content(secrets: Path, content: bytes) -> None:
    secrets.write_bytes(content)
    with pytest.raises(RuntimeError, match="cannot load Codespace secrets") as error:
        credentials.load_tokens()
    assert "private-data" not in str(error.value)
    assert error.value.__cause__ is None


def test_missing_plaintext_fails_even_when_ciphertext_exists(secrets: Path) -> None:
    secrets.with_suffix(".json.gpg").write_bytes(b"ciphertext")
    secrets.unlink()
    with pytest.raises(RuntimeError, match="cannot load Codespace secrets"):
        credentials.load_tokens()


def test_missing_gitlab_key_does_not_return_partial_credentials(secrets: Path) -> None:
    secrets.write_text(
        json.dumps({"codespace_github_token": "fixture-github-token"}), encoding="utf-8"
    )
    with pytest.raises(RuntimeError, match="cannot load gitlab token"):
        credentials.load_tokens()


def test_read_failure_does_not_expose_content(monkeypatch: pytest.MonkeyPatch) -> None:
    def read_text(*_args: object, **_kwargs: object) -> str:
        raise PermissionError("private-data")

    monkeypatch.setattr(Path, "read_text", read_text)
    with pytest.raises(RuntimeError) as error:
        credentials.load_tokens()
    assert "cannot load Codespace secrets" in str(error.value)
    assert "private-data" not in str(error.value)
    assert error.value.__cause__ is None


def test_control_loads_before_opening_transport_and_keeps_values_out_of_config(
    secrets: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config.model_validate(
        {
            "hosts": {},
            "project_defaults": {"toolpack_image": "resource", "container": {"image": "workspace"}},
        }
    )
    control = Runtime(config, transport=SimpleNamespace())  # type: ignore[arg-type]
    assert control.workspaces.token_status() == {"github": True, "gitlab": True}
    assert "fixture-github-token" not in str(config.model_dump())

    def unexpected_transport(*_args: object, **_kwargs: object) -> None:
        pytest.fail("transport must not open when credential resolution fails")

    monkeypatch.setattr("control.runtime.PodmanTransport", unexpected_transport)
    secrets.unlink()
    with pytest.raises(RuntimeError, match="cannot load Codespace secrets"):
        Runtime(config)
