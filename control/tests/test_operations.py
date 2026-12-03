"""Operation reservation, progress, and failure semantics."""

import pytest
from loguru import logger

from control.operations import OperationStore
from control.resources import Resource, ResourceConflict

WORKSPACE = Resource("home", "debug", "codespace")


def test_store_rejects_concurrent_operation_and_retains_failure() -> None:
    store = OperationStore()
    operation = store.reserve(WORKSPACE)

    with pytest.raises(ResourceConflict, match="already running"):
        store.reserve(WORKSPACE)

    with store.run(WORKSPACE) as stage:
        stage("pulling image")
        running = store.list()[0]
        assert (running.status, running.stage) == ("running", "pulling image")
        assert operation.status == "queued"
        with pytest.raises(ResourceConflict, match="still running"):
            store.dismiss_failed(WORKSPACE)
        raise RuntimeError("boom")

    assert store.list()[0].error == "RuntimeError: boom"


def test_failed_operation_can_be_replaced_and_dismissed() -> None:
    store = OperationStore()
    store.reserve(WORKSPACE)
    with store.run(WORKSPACE):
        raise RuntimeError("first failure")
    assert store.reserve(WORKSPACE).status == "queued"

    with pytest.raises(ResourceConflict, match="still queued"):
        store.dismiss_failed(WORKSPACE)

    with store.run(WORKSPACE):
        raise RuntimeError("second failure")
    assert store.dismiss_failed(WORKSPACE) is True
    assert store.dismiss_failed(WORKSPACE) is False


def test_run_removes_only_the_completed_operation() -> None:
    store = OperationStore()
    service = Resource("home", "debug")
    remote_service = Resource("office", "debug")
    store.reserve(WORKSPACE)
    others = [store.reserve(service), store.reserve(remote_service)]

    with store.run(WORKSPACE) as stage:
        stage("pulling image")
        assert len(store.list()) == 3

    assert store.list() == others


def test_run_retains_failure_and_completed_side_effects() -> None:
    store = OperationStore()
    store.reserve(WORKSPACE)
    events: list[str] = []

    with pytest.raises(RuntimeError, match="agent failed"), store.run(WORKSPACE, reraise=True):
        events.append("container created")
        raise RuntimeError("agent failed")

    failed = store.list()[0]
    assert failed.status == "failed"
    assert failed.stage == "failed"
    assert failed.error == "RuntimeError: agent failed"
    assert events == ["container created"]


def test_operation_log_does_not_expand_credentials_in_traceback() -> None:
    store = OperationStore()
    store.reserve(WORKSPACE)
    messages: list[str] = []
    provider_token = "test-provider-credential"

    def reject(_token: str) -> None:
        raise RuntimeError("provider unavailable")

    log = logger.add(messages.append, diagnose=True, backtrace=False)
    try:
        with store.run(WORKSPACE):
            reject(provider_token)
    finally:
        logger.remove(log)

    output = "".join(messages)
    assert "provider unavailable" in output
    assert provider_token not in output


def test_run_does_not_swallow_process_interruption() -> None:
    store = OperationStore()
    operation = store.reserve(WORKSPACE)

    with pytest.raises(KeyboardInterrupt), store.run(WORKSPACE):
        raise KeyboardInterrupt

    assert store.list() == [operation]
