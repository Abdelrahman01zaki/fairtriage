from __future__ import annotations

import threading
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fairtriage_api.coordinator import (
    CleanupResult,
    CleanupState,
    Coordinator,
    CoordinatorShutdownError,
    CoordinatorStartupError,
    CoordinatorState,
    CoordinatorStatus,
)
from fairtriage_api.main import create_app
from fairtriage_api.settings import ApiSettings
from fairtriage_api.windows_mutex import MutexWaitOutcome, WindowsMutexError


class FakeMutexAdapter:
    def __init__(
        self,
        outcome: MutexWaitOutcome = MutexWaitOutcome.CLEAN,
        *,
        acquire_error: Exception | None = None,
        bind_error: Exception | None = None,
        release_error: Exception | None = None,
        acquire_owned_before_error: bool = False,
    ) -> None:
        self.outcome = outcome
        self.acquire_error = acquire_error
        self.bind_error = bind_error
        self.release_error = release_error
        self.acquire_owned_before_error = acquire_owned_before_error
        self.owner_thread_id: int | None = None
        self.operation_thread_ids: list[int] = []
        self.timeout_values: list[int] = []
        self.acquire_count = 0
        self.release_count = 0
        self.close_count = 0
        self._owns_mutex = False

    @property
    def owns_mutex(self) -> bool:
        return self._owns_mutex

    def _record(self) -> None:
        current = threading.get_ident()
        self.operation_thread_ids.append(current)
        if self.owner_thread_id is not None:
            assert current == self.owner_thread_id

    def bind_to_current_thread(self) -> None:
        self.owner_thread_id = threading.get_ident()
        self._record()
        if self.bind_error is not None:
            raise self.bind_error

    def acquire(self, timeout_ms: int) -> MutexWaitOutcome:
        self._record()
        self.acquire_count += 1
        self.timeout_values.append(timeout_ms)
        if self.acquire_error is not None:
            self._owns_mutex = self.acquire_owned_before_error
            raise self.acquire_error
        if self.outcome in {MutexWaitOutcome.CLEAN, MutexWaitOutcome.ABANDONED}:
            self._owns_mutex = True
        return self.outcome

    def release(self) -> None:
        self._record()
        self.release_count += 1
        if self.release_error is not None:
            raise self.release_error
        self._owns_mutex = False

    def close(self) -> None:
        self._record()
        self.close_count += 1


def _coordinator(tmp_path: Path, adapter: FakeMutexAdapter) -> Coordinator:
    state_dir = tmp_path / "app-state"
    state_dir.mkdir()
    return Coordinator(state_dir, adapter_factory=lambda _path: adapter)


def _join_owner_thread(coordinator: Coordinator, timeout: float = 1) -> None:
    owner_thread = coordinator._thread
    if owner_thread is not None:
        owner_thread.join(timeout=timeout)
        assert not owner_thread.is_alive()


def _stop_and_join_owner(coordinator: Coordinator, timeout: float = 1) -> None:
    if coordinator._start_attempted:
        try:
            coordinator.stop(timeout=timeout)
        except CoordinatorShutdownError:
            pass
    _join_owner_thread(coordinator, timeout=timeout)


def test_startup_future_callback_can_reenter_status_after_real_acquisition(
    tmp_path: Path,
) -> None:
    coordinator = _coordinator(tmp_path, FakeMutexAdapter())
    callback_finished = threading.Event()
    callback_status: list[tuple[CoordinatorStatus | None, bool]] = []
    reader_threads: list[threading.Thread] = []

    def inspect_status(_future: object) -> None:
        reader_finished = threading.Event()
        reader_status: list[CoordinatorStatus] = []

        def read_status_from_another_thread() -> None:
            reader_status.append(coordinator.status())
            reader_finished.set()

        reader = threading.Thread(target=read_status_from_another_thread)
        reader_threads.append(reader)
        reader.start()
        reader_completed_in_callback = reader_finished.wait(timeout=1)
        callback_status.append(
            (reader_status[0] if reader_status else None, reader_completed_in_callback)
        )
        callback_finished.set()

    coordinator._startup_future.add_done_callback(inspect_status)
    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN
        assert callback_finished.wait(timeout=1)
        for reader in reader_threads:
            reader.join(timeout=1)
            assert not reader.is_alive()
        assert len(callback_status) == 1
        status, reader_completed_in_callback = callback_status[0]
        assert reader_completed_in_callback
        assert status is not None
        assert status.state == CoordinatorState.OWNED
        assert coordinator.ownership_ready
        assert status.owner_thread_alive
    finally:
        try:
            _stop_and_join_owner(coordinator)
        finally:
            for reader in reader_threads:
                if reader.ident is not None:
                    reader.join(timeout=1)
                    assert not reader.is_alive()


def test_shutdown_future_callback_sees_terminal_state_and_cannot_self_stop(
    tmp_path: Path,
) -> None:
    adapter = FakeMutexAdapter()
    coordinator = _coordinator(tmp_path, adapter)
    callback_finished = threading.Event()
    callback_status: list[tuple[CoordinatorStatus, CoordinatorStatus, bool, bool]] = []
    self_stop_errors: list[CoordinatorShutdownError] = []
    stop_initiator: list[int | None] = []
    reader_threads: list[threading.Thread] = []
    reader_statuses: list[CoordinatorStatus] = []

    class CallbackAbort(BaseException):
        pass

    def inspect_status_and_try_self_stop(_future: object) -> None:
        before = coordinator.status()
        reader_finished = threading.Event()
        reader_status: list[CoordinatorStatus] = []

        def read_status_from_another_thread() -> None:
            reader_status.append(coordinator.status())
            reader_finished.set()

        reader = threading.Thread(target=read_status_from_another_thread)
        reader_threads.append(reader)
        reader.start()
        reader_completed_in_callback = reader_finished.wait(timeout=1)
        reader_statuses.extend(reader_status)
        stop_initiator.append(before.stop_initiator_thread_id)
        try:
            coordinator.stop(timeout=0.01)
        except CoordinatorShutdownError as error:
            self_stop_errors.append(error)
        after = coordinator.status()
        callback_status.append(
            (before, after, _future.done(), reader_completed_in_callback)
        )
        callback_finished.set()
        raise CallbackAbort("callback failure must remain callback-local")

    coordinator._shutdown_future.add_done_callback(inspect_status_and_try_self_stop)
    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN
        coordinator.stop(timeout=1)
        assert callback_finished.wait(timeout=1)
        for reader in reader_threads:
            reader.join(timeout=1)
            assert not reader.is_alive()

        before, after, future_done, reader_completed_in_callback = callback_status[0]
        assert future_done
        assert reader_completed_in_callback
        assert reader_statuses[0].state == CoordinatorState.STOPPED
        assert before.state == CoordinatorState.STOPPED
        assert before.cleanup_state == CleanupState.SUCCEEDED
        assert before.owner_thread_alive
        assert after.state == CoordinatorState.STOPPED
        assert after.stop_initiator_thread_id == stop_initiator[0]
        assert after.stop_requested
        assert len(self_stop_errors) == 1
        assert "cannot stop or wait for itself" in str(self_stop_errors[0])
        assert coordinator._shutdown_future.result() is None
        assert adapter.release_count == 1
        assert adapter.close_count == 1
        assert coordinator.status().owner_thread_alive is False
    finally:
        try:
            _stop_and_join_owner(coordinator)
        finally:
            for reader in reader_threads:
                if reader.ident is not None:
                    reader.join(timeout=1)
                    assert not reader.is_alive()


def test_unexpected_owner_exception_is_observed_after_owner_exit(
    tmp_path: Path,
) -> None:
    owner_exception = threading.Event()
    original_error = OSError("injected unexpected owner exception")

    class UnexpectedAcquisitionAdapter(FakeMutexAdapter):
        def acquire(self, timeout_ms: int) -> MutexWaitOutcome:
            self._record()
            owner_exception.set()
            raise original_error

    adapter = UnexpectedAcquisitionAdapter()
    coordinator = _coordinator(tmp_path, adapter)

    try:
        with pytest.raises(OSError) as caught:
            coordinator.start()
        assert caught.value is original_error
        assert owner_exception.is_set()
        assert coordinator._shutdown_future.done()
        assert coordinator._shutdown_future.result() is None
        assert adapter.close_count == 1

        coordinator.stop(timeout=1)
        assert coordinator.status().owner_thread_alive is False
    finally:
        _join_owner_thread(coordinator)


def test_thread_start_failure_preserves_exception_without_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start_error = RuntimeError("injected thread start failure")
    factory_calls = 0
    adapter = FakeMutexAdapter()

    def create_adapter(_path: Path) -> FakeMutexAdapter:
        nonlocal factory_calls
        factory_calls += 1
        return adapter

    coordinator = Coordinator(tmp_path, adapter_factory=create_adapter)
    original_start = threading.Thread.start

    def fail_owner_start(thread: threading.Thread) -> None:
        if thread.name == "FairTriageCoordinatorOwner":
            raise start_error
        original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", fail_owner_start)

    with pytest.raises(RuntimeError) as caught:
        coordinator.start()

    assert caught.value is start_error
    assert factory_calls == 0
    assert coordinator.state == CoordinatorState.STARTUP_FAILED
    assert coordinator._thread is None
    assert coordinator._cleanup_state == CleanupState.NOT_STARTED
    assert coordinator._cleanup_result is None
    assert coordinator._startup_future.exception() is start_error
    assert coordinator._shutdown_future.result() is None
    assert adapter.release_count == 0
    assert adapter.close_count == 0
    assert coordinator.stop(timeout=0) is None


def test_adapter_factory_failure_reports_unverified_shutdown(tmp_path: Path) -> None:
    factory_error = OSError("injected adapter factory failure")
    factory_thread_ids: list[int] = []

    def fail_factory(_path: Path) -> FakeMutexAdapter:
        factory_thread_ids.append(threading.get_ident())
        raise factory_error

    coordinator = Coordinator(tmp_path, adapter_factory=fail_factory)
    try:
        with pytest.raises(OSError) as caught:
            coordinator.start()
        assert caught.value is factory_error
        _join_owner_thread(coordinator)
        assert coordinator._thread is not None
        assert factory_thread_ids == [coordinator._thread.ident]

        assert coordinator.state == CoordinatorState.SHUTDOWN_FAILED
        assert coordinator._cleanup_state == CleanupState.NOT_STARTED
        assert coordinator._cleanup_result is None
        assert coordinator._shutdown_future.done()
        with pytest.raises(
            CoordinatorShutdownError, match="cleanup could not be verified"
        ):
            coordinator._shutdown_future.result()
    finally:
        _join_owner_thread(coordinator)


def test_repeated_stop_observes_one_owner_thread_cleanup_result(tmp_path: Path) -> None:
    adapter = FakeMutexAdapter()
    coordinator = _coordinator(tmp_path, adapter)
    caller_thread_id = threading.get_ident()

    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN
        assert coordinator.stop(timeout=1) is None

        terminal_result = coordinator._cleanup_result
        assert isinstance(terminal_result, CleanupResult)
        assert terminal_result.state == CleanupState.SUCCEEDED
        assert terminal_result.release_attempted
        assert terminal_result.release_succeeded
        assert terminal_result.close_attempted
        assert terminal_result.close_succeeded
        assert terminal_result.errors == ()
        with pytest.raises(FrozenInstanceError):
            terminal_result.state = CleanupState.FAILED  # type: ignore[misc]

        assert coordinator.stop(timeout=1) is None
        assert coordinator._cleanup_result is terminal_result
        assert adapter.release_count == 1
        assert adapter.close_count == 1
        assert len(set(adapter.operation_thread_ids)) == 1
        assert adapter.owner_thread_id != caller_thread_id
    finally:
        _stop_and_join_owner(coordinator)


def test_readiness_wins_before_later_stop_and_startup_result_stays_clean(
    tmp_path: Path,
) -> None:
    coordinator = _coordinator(tmp_path, FakeMutexAdapter())

    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN
        assert coordinator.state == CoordinatorState.OWNED
        assert coordinator.ownership_ready
        assert coordinator._startup_future.result() is MutexWaitOutcome.CLEAN

        assert coordinator.stop(timeout=1) is None
        assert coordinator._startup_future.result() is MutexWaitOutcome.CLEAN
        assert coordinator.state == CoordinatorState.STOPPED
    finally:
        _stop_and_join_owner(coordinator)


def test_repeated_start_is_explicitly_rejected(tmp_path: Path) -> None:
    adapter = FakeMutexAdapter()
    coordinator = _coordinator(tmp_path, adapter)

    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN
        with pytest.raises(CoordinatorStartupError, match="can only be started once"):
            coordinator.start()
        coordinator.stop()
    finally:
        _stop_and_join_owner(coordinator)


def test_stop_before_start_is_explicitly_rejected(tmp_path: Path) -> None:
    adapter = FakeMutexAdapter()
    coordinator = _coordinator(tmp_path, adapter)

    with pytest.raises(
        CoordinatorShutdownError, match="cannot stop before it has started"
    ):
        coordinator.stop()


def test_stop_requested_during_acquisition_prevents_readiness(tmp_path: Path) -> None:
    acquire_started = threading.Event()
    allow_acquire = threading.Event()
    stop_request_observed = threading.Event()

    class BlockingAcquireAdapter(FakeMutexAdapter):
        def acquire(self, timeout_ms: int) -> MutexWaitOutcome:
            self._record()
            self.acquire_count += 1
            self.timeout_values.append(timeout_ms)
            acquire_started.set()
            assert allow_acquire.wait(timeout=2)
            self._owns_mutex = True
            return MutexWaitOutcome.CLEAN

    adapter = BlockingAcquireAdapter()
    coordinator = _coordinator(tmp_path, adapter)
    start_results: list[BaseException | MutexWaitOutcome] = []

    def call_start() -> None:
        try:
            start_results.append(coordinator.start())
        except BaseException as error:
            start_results.append(error)

    def release_acquisition_after_stop_request() -> None:
        if coordinator._stop_requested.wait(timeout=2):
            stop_request_observed.set()
            allow_acquire.set()

    start_thread = threading.Thread(target=call_start)
    release_thread = threading.Thread(target=release_acquisition_after_stop_request)
    try:
        start_thread.start()
        assert acquire_started.wait(timeout=1)
        release_thread.start()

        assert coordinator.stop(timeout=2) is None
        assert stop_request_observed.wait(timeout=1)
        start_thread.join(timeout=1)
        assert not start_thread.is_alive()
        assert len(start_results) == 1
        assert isinstance(start_results[0], CoordinatorStartupError)
        assert "stopped before clean ownership" in str(start_results[0])
        assert coordinator.state == CoordinatorState.STOPPED
        assert not coordinator.ownership_ready
        assert adapter.release_count == 1
        assert adapter.close_count == 1
    finally:
        allow_acquire.set()
        try:
            _stop_and_join_owner(coordinator, timeout=2)
        finally:
            if start_thread.ident is not None:
                start_thread.join(timeout=1)
            if release_thread.ident is not None:
                release_thread.join(timeout=1)


def test_stop_during_adapter_construction_prevents_readiness(tmp_path: Path) -> None:
    factory_entered = threading.Event()
    allow_factory_return = threading.Event()
    stop_request_observed = threading.Event()
    factory_thread_ids: list[int] = []
    adapter = FakeMutexAdapter()

    def blocking_factory(_path: Path) -> FakeMutexAdapter:
        factory_thread_ids.append(threading.get_ident())
        factory_entered.set()
        assert allow_factory_return.wait(timeout=2)
        return adapter

    coordinator = Coordinator(tmp_path, adapter_factory=blocking_factory)
    start_results: list[BaseException | MutexWaitOutcome] = []

    def call_start() -> None:
        try:
            start_results.append(coordinator.start())
        except BaseException as error:
            start_results.append(error)

    def release_factory_after_stop_request() -> None:
        if coordinator._stop_requested.wait(timeout=2):
            stop_request_observed.set()
            allow_factory_return.set()

    start_thread = threading.Thread(target=call_start)
    release_thread = threading.Thread(target=release_factory_after_stop_request)
    try:
        start_thread.start()
        assert factory_entered.wait(timeout=1)
        release_thread.start()

        assert coordinator.stop(timeout=2) is None
        assert stop_request_observed.wait(timeout=1)
        start_thread.join(timeout=1)
        assert not start_thread.is_alive()
        assert len(start_results) == 1
        assert isinstance(start_results[0], CoordinatorStartupError)
        assert "stopped before clean ownership" in str(start_results[0])
        assert not coordinator.ownership_ready
        assert factory_thread_ids == [adapter.owner_thread_id]
        assert adapter.release_count == 1
        assert adapter.close_count == 1
        assert len(set(adapter.operation_thread_ids)) == 1
    finally:
        allow_factory_return.set()
        try:
            _stop_and_join_owner(coordinator, timeout=2)
        finally:
            if start_thread.ident is not None:
                start_thread.join(timeout=1)
            if release_thread.ident is not None:
                release_thread.join(timeout=1)


def test_concurrent_stop_callers_only_one_initiates_shutdown(tmp_path: Path) -> None:
    adapter = FakeMutexAdapter()
    coordinator = _coordinator(tmp_path, adapter)
    both_entered = threading.Barrier(3)
    results: list[BaseException | None] = []
    results_lock = threading.Lock()
    shutdown_callback_count = 0

    def count_shutdown_publication(_future: object) -> None:
        nonlocal shutdown_callback_count
        shutdown_callback_count += 1

    coordinator._shutdown_future.add_done_callback(count_shutdown_publication)

    def stop_coordinator() -> None:
        try:
            both_entered.wait(timeout=1)
            coordinator.stop(timeout=1)
            result: BaseException | None = None
        except BaseException as error:
            result = error
        with results_lock:
            results.append(result)

    first = threading.Thread(target=stop_coordinator)
    second = threading.Thread(target=stop_coordinator)
    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN
        first.start()
        second.start()
        both_entered.wait(timeout=1)
        first.join(timeout=1)
        second.join(timeout=1)

        assert not first.is_alive()
        assert not second.is_alive()
        assert len(results) == 2
        assert all(result is None for result in results)
        assert coordinator._shutdown_future.done()
        assert coordinator._shutdown_future.result() is None
        assert shutdown_callback_count == 1
        status = coordinator.status()
        assert status.stop_requested
        assert status.stop_initiator_thread_id is not None
        assert status.cleanup_state == CleanupState.SUCCEEDED
        assert status.owner_thread_alive is False
        assert status.final_cleanup_error is None
        assert coordinator._stop_initiated is True
        assert coordinator.state == CoordinatorState.STOPPED
        assert adapter.release_count == 1
        assert adapter.close_count == 1
        assert coordinator.stop(timeout=1) is None
        assert adapter.release_count == 1
        assert adapter.close_count == 1
    finally:
        both_entered.abort()
        try:
            _stop_and_join_owner(coordinator)
        finally:
            if first.ident is not None:
                first.join(timeout=1)
            if second.ident is not None:
                second.join(timeout=1)


def test_clean_ownership_uses_one_wait_and_all_mutex_calls_share_owner_thread(
    tmp_path: Path,
) -> None:
    adapter = FakeMutexAdapter()
    coordinator = _coordinator(tmp_path, adapter)
    caller_thread_id = threading.get_ident()

    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN
        assert coordinator.state == CoordinatorState.OWNED
        assert coordinator.ownership_ready
        assert coordinator.admission_enabled is False
        coordinator.stop()

        assert adapter.acquire_count == 1
        assert adapter.timeout_values == [10_000]
        assert adapter.release_count == 1
        assert adapter.close_count == 1
        assert len(set(adapter.operation_thread_ids)) == 1
        assert adapter.owner_thread_id != caller_thread_id
        assert coordinator.state == CoordinatorState.STOPPED
    finally:
        _stop_and_join_owner(coordinator)


def test_abandoned_acquisition_fails_closed_and_releases_without_admission(
    tmp_path: Path,
) -> None:
    adapter = FakeMutexAdapter(MutexWaitOutcome.ABANDONED)
    coordinator = _coordinator(tmp_path, adapter)

    with pytest.raises(CoordinatorStartupError, match="recovery is not implemented"):
        coordinator.start()
    _join_owner_thread(coordinator)

    assert coordinator.last_outcome == MutexWaitOutcome.ABANDONED
    assert coordinator.state == CoordinatorState.RECOVERY_REQUIRED
    assert not coordinator.ownership_ready
    assert not coordinator.admission_enabled
    assert adapter.acquire_count == 1
    assert adapter.release_count == 1
    assert adapter.close_count == 1
    assert len(set(adapter.operation_thread_ids)) == 1


def test_timeout_is_non_admitting_and_does_not_release_unowned_mutex(
    tmp_path: Path,
) -> None:
    adapter = FakeMutexAdapter(MutexWaitOutcome.TIMEOUT)
    coordinator = _coordinator(tmp_path, adapter)

    with pytest.raises(CoordinatorStartupError, match="timed out"):
        coordinator.start()
    _join_owner_thread(coordinator)

    assert coordinator.last_outcome == MutexWaitOutcome.TIMEOUT
    assert coordinator.state == CoordinatorState.TIMED_OUT
    assert adapter.timeout_values == [10_000]
    assert adapter.release_count == 0
    assert adapter.close_count == 1
    assert len(set(adapter.operation_thread_ids)) == 1


def test_api_failure_is_non_admitting_and_closes_partial_resources(
    tmp_path: Path,
) -> None:
    adapter = FakeMutexAdapter(
        acquire_error=WindowsMutexError("injected API failure", 5)
    )
    coordinator = _coordinator(tmp_path, adapter)

    with pytest.raises(WindowsMutexError, match="injected API failure"):
        coordinator.start()
    _join_owner_thread(coordinator)

    assert coordinator.state == CoordinatorState.API_FAILED
    assert not coordinator.ownership_ready
    assert not coordinator.admission_enabled
    assert adapter.acquire_count == 1
    assert adapter.release_count == 0
    assert adapter.close_count == 1
    assert len(set(adapter.operation_thread_ids)) == 1


def test_partial_adapter_initialization_is_closed_on_owner_thread(
    tmp_path: Path,
) -> None:
    adapter = FakeMutexAdapter(bind_error=OSError("injected bind failure"))
    coordinator = _coordinator(tmp_path, adapter)

    with pytest.raises(OSError, match="injected bind failure"):
        coordinator.start()
    _join_owner_thread(coordinator)

    assert adapter.acquire_count == 0
    assert adapter.release_count == 0
    assert adapter.close_count == 1
    assert len(set(adapter.operation_thread_ids)) == 1


def test_partial_failure_after_acquisition_releases_once_on_owner_thread(
    tmp_path: Path,
) -> None:
    adapter = FakeMutexAdapter(
        acquire_error=OSError("injected post-acquire failure"),
        acquire_owned_before_error=True,
    )
    coordinator = _coordinator(tmp_path, adapter)

    with pytest.raises(OSError, match="post-acquire failure"):
        coordinator.start()
    _join_owner_thread(coordinator)

    assert not coordinator.ownership_ready
    assert adapter.release_count == 1
    assert adapter.close_count == 1
    assert len(set(adapter.operation_thread_ids)) == 1


def test_release_failure_is_preserved_and_close_follows_on_owner_thread(
    tmp_path: Path,
) -> None:
    release_error = OSError("injected release failure")

    class ReleaseFailureAdapter(FakeMutexAdapter):
        def __init__(self) -> None:
            super().__init__(release_error=release_error)
            self.cleanup_order: list[str] = []

        def release(self) -> None:
            self.cleanup_order.append("release")
            super().release()

        def close(self) -> None:
            self.cleanup_order.append("close")
            super().close()

    adapter = ReleaseFailureAdapter()
    coordinator = _coordinator(tmp_path, adapter)

    try:
        coordinator.start()
        with pytest.raises(CoordinatorShutdownError, match="release failed"):
            coordinator.stop()

        assert coordinator.state == CoordinatorState.SHUTDOWN_FAILED
        assert coordinator._shutdown_future.done()
        with pytest.raises(CoordinatorShutdownError, match="release failed"):
            coordinator._shutdown_future.result()
        result = coordinator._cleanup_result
        assert isinstance(result, CleanupResult)
        assert result.state == CleanupState.FAILED
        assert result.release_attempted
        assert not result.release_succeeded
        assert result.close_attempted
        assert result.close_succeeded
        assert result.errors == (release_error,)
        assert adapter.cleanup_order == ["release", "close"]
        assert adapter.release_count == 1
        assert adapter.close_count == 1
        assert len(set(adapter.operation_thread_ids)) == 1
    finally:
        _stop_and_join_owner(coordinator)


def test_release_success_followed_by_close_failure_is_terminal_failure(
    tmp_path: Path,
) -> None:
    close_error = OSError("release succeeded, close failed")

    class ReleaseThenCloseFailureAdapter(FakeMutexAdapter):
        def __init__(self) -> None:
            super().__init__()
            self.cleanup_order: list[str] = []

        def release(self) -> None:
            self.cleanup_order.append("release")
            super().release()

        def close(self) -> None:
            self._record()
            self.cleanup_order.append("close")
            self.close_count += 1
            raise close_error

    adapter = ReleaseThenCloseFailureAdapter()
    coordinator = _coordinator(tmp_path, adapter)

    try:
        coordinator.start()
        with pytest.raises(CoordinatorShutdownError, match="handle close failed"):
            coordinator.stop(timeout=1)

        result = coordinator._cleanup_result
        assert isinstance(result, CleanupResult)
        assert result.state == CleanupState.FAILED
        assert result.release_attempted
        assert result.release_succeeded
        assert result.close_attempted
        assert not result.close_succeeded
        assert result.errors == (close_error,)
        assert adapter.cleanup_order == ["release", "close"]
        assert adapter.release_count == 1
        assert adapter.close_count == 1
        assert coordinator.status().cleanup_state == CleanupState.FAILED
        assert not coordinator.status().owner_thread_alive
        assert coordinator._shutdown_future.done()
        with pytest.raises(CoordinatorShutdownError, match="handle close failed"):
            coordinator._shutdown_future.result()
    finally:
        _stop_and_join_owner(coordinator)


def test_close_failure_is_failed_terminal_cleanup(tmp_path: Path) -> None:
    close_error = OSError("injected close failure")

    class CloseFailureAdapter(FakeMutexAdapter):
        def close(self) -> None:
            self._record()
            self.close_count += 1
            raise close_error

    adapter = CloseFailureAdapter()
    coordinator = _coordinator(tmp_path, adapter)

    try:
        coordinator.start()
        with pytest.raises(CoordinatorShutdownError, match="handle close failed"):
            coordinator.stop(timeout=1)

        assert coordinator.state == CoordinatorState.SHUTDOWN_FAILED
        assert coordinator._shutdown_future.done()
        with pytest.raises(CoordinatorShutdownError, match="handle close failed"):
            coordinator._shutdown_future.result()
        result = coordinator._cleanup_result
        assert isinstance(result, CleanupResult)
        assert result.state == CleanupState.FAILED
        assert result.release_attempted
        assert result.release_succeeded
        assert result.close_attempted
        assert not result.close_succeeded
        assert result.errors == (close_error,)
        assert adapter.release_count == 1
        assert adapter.close_count == 1
    finally:
        _stop_and_join_owner(coordinator)


def test_finite_shutdown_timeout_preserves_in_progress_owner_cleanup(
    tmp_path: Path,
) -> None:
    cleanup_started = threading.Event()
    allow_cleanup = threading.Event()

    class BlockingCleanupAdapter(FakeMutexAdapter):
        def close(self) -> None:
            self._record()
            self.close_count += 1
            cleanup_started.set()
            assert allow_cleanup.wait(timeout=2)

    adapter = BlockingCleanupAdapter()
    coordinator = _coordinator(tmp_path, adapter)
    observer_results: list[BaseException | None] = []

    def observe_after_timeout() -> None:
        try:
            coordinator.stop(timeout=1)
            observer_results.append(None)
        except BaseException as error:
            observer_results.append(error)

    observer = threading.Thread(target=observe_after_timeout)
    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN

        with pytest.raises(CoordinatorShutdownError, match="shutdown bound"):
            coordinator.stop(timeout=0.01)

        assert cleanup_started.wait(timeout=1)
        initial_status = coordinator.status()
        assert coordinator.shutdown_timed_out
        assert initial_status.shutdown_wait_timed_out
        assert initial_status.owner_thread_alive
        assert initial_status.cleanup_state == CleanupState.IN_PROGRESS
        assert coordinator.state == CoordinatorState.STOPPING
        assert not coordinator._shutdown_future.done()
        assert adapter.release_count == 1
        assert adapter.close_count == 1

        allow_cleanup.set()
        _join_owner_thread(coordinator)

        assert coordinator.state == CoordinatorState.STOPPED
        assert coordinator.shutdown_timed_out
        assert not coordinator.shutdown_owner_alive
        final_status = coordinator.status()
        assert final_status.shutdown_wait_timed_out
        assert not final_status.owner_thread_alive
        assert final_status.cleanup_state == CleanupState.SUCCEEDED
        assert final_status.final_cleanup_error is None
        assert coordinator._shutdown_future.done()
        assert coordinator._shutdown_future.result() is None

        observer.start()
        observer.join(timeout=1)
        assert not observer.is_alive()
        assert observer_results == [None]
        assert adapter.release_count == 1
        assert adapter.close_count == 1
    finally:
        allow_cleanup.set()
        try:
            _stop_and_join_owner(coordinator)
        finally:
            if observer.ident is not None:
                observer.join(timeout=1)


def test_timeout_then_release_failure_preserves_timeout_and_final_failure(
    tmp_path: Path,
) -> None:
    release_started = threading.Event()
    allow_release = threading.Event()
    release_error = OSError("injected post-timeout release failure")

    class BlockingReleaseFailureAdapter(FakeMutexAdapter):
        def release(self) -> None:
            self._record()
            self.release_count += 1
            release_started.set()
            assert allow_release.wait(timeout=2)
            raise release_error

    adapter = BlockingReleaseFailureAdapter(release_error=OSError("unused"))
    coordinator = _coordinator(tmp_path, adapter)
    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN

        with pytest.raises(CoordinatorShutdownError, match="shutdown bound"):
            coordinator.stop(timeout=0.01)

        assert release_started.wait(timeout=1)
        assert coordinator.shutdown_timed_out
        assert coordinator.shutdown_owner_alive
        assert not coordinator._shutdown_future.done()

        allow_release.set()
        _join_owner_thread(coordinator)

        assert coordinator.shutdown_timed_out
        assert not coordinator.shutdown_owner_alive
        assert coordinator.state == CoordinatorState.SHUTDOWN_FAILED
        release_status = coordinator.status()
        assert release_status.shutdown_wait_timed_out
        assert not release_status.owner_thread_alive
        assert release_status.cleanup_state == CleanupState.FAILED
        assert release_status.final_cleanup_error is not None
        assert "release failed" in str(release_status.final_cleanup_error)
        assert coordinator._shutdown_future.done()
        with pytest.raises(CoordinatorShutdownError, match="release failed"):
            coordinator._shutdown_future.result()
        assert coordinator._cleanup_result is not None
        assert coordinator._cleanup_result.errors == (release_error,)
    finally:
        allow_release.set()
        _stop_and_join_owner(coordinator)


def test_timeout_then_close_failure_preserves_timeout_and_final_failure(
    tmp_path: Path,
) -> None:
    close_started = threading.Event()
    allow_close = threading.Event()
    close_error = OSError("injected post-timeout close failure")

    class BlockingCloseFailureAdapter(FakeMutexAdapter):
        def close(self) -> None:
            self._record()
            self.close_count += 1
            close_started.set()
            assert allow_close.wait(timeout=2)
            raise close_error

    adapter = BlockingCloseFailureAdapter()
    coordinator = _coordinator(tmp_path, adapter)
    try:
        assert coordinator.start() == MutexWaitOutcome.CLEAN

        with pytest.raises(CoordinatorShutdownError, match="shutdown bound"):
            coordinator.stop(timeout=0.01)

        assert close_started.wait(timeout=1)
        assert coordinator.shutdown_timed_out
        assert coordinator.shutdown_owner_alive
        assert not coordinator._shutdown_future.done()

        allow_close.set()
        _join_owner_thread(coordinator)

        assert coordinator.shutdown_timed_out
        assert not coordinator.shutdown_owner_alive
        assert coordinator.state == CoordinatorState.SHUTDOWN_FAILED
        close_status = coordinator.status()
        assert close_status.shutdown_wait_timed_out
        assert not close_status.owner_thread_alive
        assert close_status.cleanup_state == CleanupState.FAILED
        assert close_status.final_cleanup_error is not None
        assert "handle close failed" in str(close_status.final_cleanup_error)
        assert coordinator._shutdown_future.done()
        with pytest.raises(CoordinatorShutdownError, match="handle close failed"):
            coordinator._shutdown_future.result()
        assert coordinator._cleanup_result is not None
        assert coordinator._cleanup_result.errors == (close_error,)
    finally:
        allow_close.set()
        _stop_and_join_owner(coordinator)


def test_shutdown_does_not_report_success_if_owner_thread_remains_alive(
    tmp_path: Path,
) -> None:
    class StuckThread:
        def __init__(self) -> None:
            self.join_timeout: float | None = None

        def join(self, timeout: float | None = None) -> None:
            self.join_timeout = timeout

        def is_alive(self) -> bool:
            return True

    coordinator = _coordinator(tmp_path, FakeMutexAdapter())
    coordinator._start_attempted = True
    stuck = StuckThread()
    coordinator._thread = stuck  # type: ignore[assignment]
    coordinator._thread_started = True
    coordinator._state = CoordinatorState.OWNED

    with pytest.raises(CoordinatorShutdownError, match="did not terminate"):
        coordinator.stop(timeout=0)

    assert stuck.join_timeout == 0
    assert coordinator.state == CoordinatorState.STOPPING


def test_ownership_disabled_application_preserves_health_behavior() -> None:
    app = create_app(ApiSettings())

    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert app.state.coordinator is None


def test_application_state_directory_must_be_existing_absolute_and_separate(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    artifacts = tmp_path / "artifacts"

    settings = ApiSettings(application_state_dir=state_dir, artifact_root=artifacts)
    assert settings.application_state_dir == state_dir

    with pytest.raises(ValueError, match="absolute"):
        ApiSettings(application_state_dir=Path("relative-state"))
    with pytest.raises(ValueError, match="already exist"):
        ApiSettings(application_state_dir=tmp_path / "missing")
    with pytest.raises(ValueError, match="must be separate"):
        ApiSettings(application_state_dir=state_dir, artifact_root=state_dir)
