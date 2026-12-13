"""Coordinator startup and lifecycle state foundation."""

from __future__ import annotations

import threading
from concurrent.futures import Future, wait
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from time import monotonic
from typing import Callable, Final, Protocol

from fairtriage_api.windows_mutex import (
    MutexWaitOutcome,
    WindowsNamedMutexAdapter,
)

ACQUISITION_TIMEOUT_MS: Final[int] = 10_000

# FastAPI shutdown wait bound in seconds; distinct from mutex acquisition.
SHUTDOWN_TIMEOUT_SECONDS: Final[float] = 10.0


class CoordinatorState(Enum):
    NEW = auto()
    STARTING = auto()
    OWNED = auto()
    RECOVERY_REQUIRED = auto()
    TIMED_OUT = auto()
    API_FAILED = auto()
    STARTUP_FAILED = auto()
    STOPPING = auto()
    STOPPED = auto()
    SHUTDOWN_FAILED = auto()


class CoordinatorError(RuntimeError):
    """Base error for coordinator startup and shutdown failures."""


class CoordinatorStartupError(CoordinatorError):
    """Coordinator startup did not reach clean ownership."""


class CoordinatorShutdownError(CoordinatorError):
    """Coordinator shutdown could not be confirmed as successful."""


class CleanupState(Enum):
    NOT_STARTED = auto()
    IN_PROGRESS = auto()
    SUCCEEDED = auto()
    FAILED = auto()


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """Immutable terminal evidence for one cleanup operation."""

    state: CleanupState
    release_attempted: bool
    release_succeeded: bool
    close_attempted: bool
    close_succeeded: bool
    errors: tuple[BaseException, ...]


@dataclass(frozen=True, slots=True)
class CoordinatorStatus:
    """Read-only snapshot of lifecycle status and cleanup evidence."""

    state: CoordinatorState
    cleanup_state: CleanupState
    owner_thread_alive: bool
    stop_requested: bool
    stop_initiator_thread_id: int | None
    final_cleanup_error: BaseException | None
    shutdown_wait_timed_out: bool


class MutexAdapter(Protocol):
    """Thread-affine mutex operations supplied by the platform adapter."""

    @property
    def owns_mutex(self) -> bool: ...

    def bind_to_current_thread(self) -> None: ...

    def acquire(self, timeout_ms: int) -> MutexWaitOutcome: ...

    def release(self) -> None: ...

    def close(self) -> None: ...


AdapterFactory = Callable[[Path], MutexAdapter]


class Coordinator:
    """Coordinate startup on one dedicated owner thread.

    ``stop(timeout)`` bounds the caller's wait, not adapter operations. It cannot
    interrupt blocked adapter work, so the owner may remain alive after timeout.
    Resource cleanup remains owner-thread-affine.
    """

    def __init__(
        self,
        state_dir: Path,
        *,
        adapter_factory: AdapterFactory | None = None,
    ) -> None:
        self._state_dir = Path(state_dir)
        self._adapter_factory: AdapterFactory = (
            adapter_factory or WindowsNamedMutexAdapter
        )
        self._lock = threading.RLock()
        self._state = CoordinatorState.NEW
        self._start_attempted: bool = False
        self._ownership_ready = False
        self._admission_enabled = False
        self._last_outcome: MutexWaitOutcome | None = None
        self._startup_outcome_reserved: bool = False
        self._shutdown_outcome_reserved: bool = False
        self._startup_future: Future[MutexWaitOutcome] = Future()
        self._shutdown_future: Future[None] = Future()
        self._stop_requested = threading.Event()
        self._stop_initiated = False
        self._stop_initiator_thread_id: int | None = None
        self._shutdown_wait_timed_out = False
        self._cleanup_state = CleanupState.NOT_STARTED
        self._cleanup_result: CleanupResult | None = None
        self._final_cleanup_error: BaseException | None = None
        self._adapter: MutexAdapter | None = None
        self._thread: threading.Thread | None = None
        self._thread_started = False

    @property
    def state(self) -> CoordinatorState:
        with self._lock:
            return self._state

    @property
    def ownership_ready(self) -> bool:
        with self._lock:
            return self._ownership_ready

    @property
    def admission_enabled(self) -> bool:
        with self._lock:
            return self._admission_enabled

    @property
    def last_outcome(self) -> MutexWaitOutcome | None:
        with self._lock:
            return self._last_outcome

    @property
    def shutdown_timed_out(self) -> bool:
        with self._lock:
            return self._shutdown_wait_timed_out

    @property
    def shutdown_owner_alive(self) -> bool:
        with self._lock:
            thread = self._thread
        return thread is not None and thread.is_alive()

    def status(self) -> CoordinatorStatus:
        with self._lock:
            thread = self._thread
            return CoordinatorStatus(
                state=self._state,
                cleanup_state=self._cleanup_state,
                owner_thread_alive=thread is not None and thread.is_alive(),
                stop_requested=self._stop_requested.is_set(),
                stop_initiator_thread_id=self._stop_initiator_thread_id,
                final_cleanup_error=self._final_cleanup_error,
                shutdown_wait_timed_out=self._shutdown_wait_timed_out,
            )

    def start(self) -> MutexWaitOutcome:
        with self._lock:
            if self._start_attempted:
                raise CoordinatorStartupError("coordinator can only be started once")
            self._start_attempted = True
            self._state = CoordinatorState.STARTING

        try:
            owner_thread = threading.Thread(
                target=self._run,
                name="FairTriageCoordinatorOwner",
                daemon=False,
            )
        except BaseException as error:
            self._handle_thread_start_failure(error)
            return self._startup_future.result()

        with self._lock:
            self._thread = owner_thread
        try:
            owner_thread.start()
        except BaseException as error:
            self._handle_thread_start_failure(error)
            return self._startup_future.result()

        with self._lock:
            self._thread_started = True
        return self._startup_future.result()

    def stop(self, timeout: float = SHUTDOWN_TIMEOUT_SECONDS) -> None:
        """Request owner-thread cleanup; timeout bounds only the caller's wait."""
        deadline = monotonic() + max(0.0, timeout)
        with self._lock:
            if self._thread is not None and threading.current_thread() is self._thread:
                raise CoordinatorShutdownError(
                    "owner thread cannot stop or wait for itself"
                )
            if not self._start_attempted:
                raise CoordinatorShutdownError("cannot stop before it has started")

            if not self._shutdown_outcome_reserved:
                if not self._stop_initiated:
                    self._stop_initiated = True
                    self._stop_initiator_thread_id = threading.get_ident()
                    self._stop_requested.set()
                if self._state in {CoordinatorState.STARTING, CoordinatorState.OWNED}:
                    self._state = CoordinatorState.STOPPING
            thread = self._thread
            thread_started = self._thread_started

        if thread is None or not thread_started:
            remaining = max(0.0, deadline - monotonic())
            done, _ = wait((self._shutdown_future,), timeout=remaining)
            if not done:
                self._record_shutdown_wait_timeout()
                raise CoordinatorShutdownError(
                    "coordinator did not terminate within the shutdown bound: "
                    "no shutdown outcome was published"
                )

        with self._lock:
            thread = self._thread
            thread_started = self._thread_started

        if thread is not None and (thread_started or thread.is_alive()):
            remaining = max(0.0, deadline - monotonic())
            thread.join(timeout=remaining)
            if thread.is_alive():
                self._record_shutdown_wait_timeout()
                raise CoordinatorShutdownError(
                    "owner thread did not terminate within the shutdown bound"
                )

        if not self._shutdown_future.done():
            raise CoordinatorShutdownError(
                "owner thread terminated without publishing a shutdown outcome"
            )
        self._shutdown_future.result()

    def _record_shutdown_wait_timeout(self) -> None:
        with self._lock:
            self._shutdown_wait_timed_out = True

    def _run(self) -> None:
        with self._lock:
            stop_before_adapter = self._stop_requested.is_set()
        if stop_before_adapter:
            self._handle_stop_before_adapter()
            return

        try:
            adapter = self._adapter_factory(self._state_dir)
        except BaseException as error:
            self._handle_startup_failure(
                error,
                None,
                failure_state=CoordinatorState.API_FAILED,
                cleanup_unverified=True,
            )
            return

        with self._lock:
            self._adapter = adapter
        try:
            adapter.bind_to_current_thread()
            outcome = adapter.acquire(ACQUISITION_TIMEOUT_MS)
        except BaseException as error:
            self._handle_startup_failure(
                error,
                adapter,
                failure_state=CoordinatorState.API_FAILED,
            )
            return

        with self._lock:
            self._last_outcome = outcome

        if outcome is MutexWaitOutcome.CLEAN:
            self._handle_clean_acquisition(adapter)
            return
        if outcome is MutexWaitOutcome.ABANDONED:
            startup_error = CoordinatorStartupError(
                "abandoned mutex ownership detected; recovery is not implemented"
            )
            self._handle_startup_failure(
                startup_error,
                adapter,
                failure_state=CoordinatorState.RECOVERY_REQUIRED,
            )
            return
        if outcome is MutexWaitOutcome.TIMEOUT:
            startup_error = CoordinatorStartupError(
                "coordinator mutex acquisition timed out"
            )
            self._handle_startup_failure(
                startup_error,
                adapter,
                failure_state=CoordinatorState.TIMED_OUT,
            )
            return

        self._handle_startup_failure(
            CoordinatorStartupError(
                "coordinator returned an unsupported mutex outcome"
            ),
            adapter,
            failure_state=CoordinatorState.API_FAILED,
        )

    def _handle_stop_before_adapter(self) -> None:
        startup_error = CoordinatorStartupError(
            "coordinator stopped before owner-thread startup"
        )
        with self._lock:
            self._ownership_ready = False
            self._state = CoordinatorState.STARTUP_FAILED
            if not self._startup_outcome_reserved:
                self._startup_outcome_reserved = True
                publish_startup = True
            else:
                publish_startup = False
            if not self._shutdown_outcome_reserved:
                self._shutdown_outcome_reserved = True
                publish_shutdown = True
            else:
                publish_shutdown = False

        if publish_shutdown:
            self._publish_shutdown_result()
        if publish_startup:
            self._publish_startup_exception(startup_error)

    def _handle_clean_acquisition(self, adapter: MutexAdapter) -> None:
        startup_error: CoordinatorStartupError | None = None
        with self._lock:
            if self._stop_requested.is_set():
                self._state = CoordinatorState.STOPPING
                self._ownership_ready = False
                startup_error = CoordinatorStartupError(
                    "coordinator stopped before clean ownership was published"
                )
                self._startup_outcome_reserved = True
            else:
                self._state = CoordinatorState.OWNED
                self._ownership_ready = True
                self._adapter = adapter
                self._startup_outcome_reserved = True

        if startup_error is not None:
            self._publish_startup_exception(startup_error)
            cleanup_result = self._cleanup_adapter_once(adapter)
            self._finish_owner_exit(cleanup_result, CoordinatorState.STOPPED)
            return

        self._publish_startup_result(MutexWaitOutcome.CLEAN)
        try:
            self._stop_requested.wait()
        except BaseException as owner_error:
            cleanup_result = self._cleanup_adapter_once(adapter)
            self._finish_owner_exit(
                cleanup_result,
                CoordinatorState.SHUTDOWN_FAILED,
                owner_error=owner_error,
            )
            return

        cleanup_result = self._cleanup_adapter_once(adapter)
        self._finish_owner_exit(cleanup_result, CoordinatorState.STOPPED)

    def _handle_startup_failure(
        self,
        primary_error: BaseException,
        adapter: MutexAdapter | None,
        *,
        failure_state: CoordinatorState,
        cleanup_unverified: bool = False,
    ) -> None:
        cleanup_result = (
            self._cleanup_adapter_once(adapter) if adapter is not None else None
        )
        startup_error = primary_error
        shutdown_error: CoordinatorShutdownError | None = None
        if cleanup_unverified:
            shutdown_error = CoordinatorShutdownError(
                "cleanup could not be verified because adapter construction "
                "raised before returning an adapter"
            )
        elif cleanup_result is not None and cleanup_result.state is CleanupState.FAILED:
            cleanup_details = (
                str(self._final_cleanup_error)
                if self._final_cleanup_error is not None
                else "; ".join(str(error) for error in cleanup_result.errors)
            )
            shutdown_error = CoordinatorShutdownError(
                f"startup cleanup failed: {cleanup_details}"
            )
            startup_error = CoordinatorStartupError(
                f"{primary_error}; {shutdown_error}"
            )
            startup_error.__cause__ = primary_error

        with self._lock:
            self._ownership_ready = False
            self._state = (
                CoordinatorState.SHUTDOWN_FAILED
                if shutdown_error is not None
                else failure_state
            )
            if not self._startup_outcome_reserved:
                self._startup_outcome_reserved = True
                publish_startup = True
            else:
                publish_startup = False
            if not self._shutdown_outcome_reserved:
                self._shutdown_outcome_reserved = True
                publish_shutdown = True
            else:
                publish_shutdown = False
            if shutdown_error is not None:
                self._final_cleanup_error = shutdown_error

        if publish_shutdown:
            if shutdown_error is None:
                self._publish_shutdown_result()
            else:
                self._publish_shutdown_exception(shutdown_error)
        if publish_startup:
            self._publish_startup_exception(startup_error)

    def _handle_thread_start_failure(self, error: BaseException) -> None:
        with self._lock:
            self._thread = None
            self._thread_started = False
            self._ownership_ready = False
            self._state = CoordinatorState.STARTUP_FAILED
            if not self._startup_outcome_reserved:
                self._startup_outcome_reserved = True
                publish_startup = True
            else:
                publish_startup = False
            if not self._shutdown_outcome_reserved:
                self._shutdown_outcome_reserved = True
                publish_shutdown = True
            else:
                publish_shutdown = False

        if publish_shutdown:
            self._publish_shutdown_result()
        if publish_startup:
            self._publish_startup_exception(error)

    def _cleanup_adapter_once(self, adapter: MutexAdapter) -> CleanupResult:
        with self._lock:
            if self._thread is None or threading.current_thread() is not self._thread:
                raise CoordinatorShutdownError(
                    "adapter cleanup must run on the coordinator owner thread"
                )
            if self._cleanup_result is not None:
                return self._cleanup_result
            if self._cleanup_state is CleanupState.IN_PROGRESS:
                raise CoordinatorShutdownError("adapter cleanup is already in progress")
            if self._cleanup_state is not CleanupState.NOT_STARTED:
                raise CoordinatorShutdownError("adapter cleanup has no terminal result")
            self._cleanup_state = CleanupState.IN_PROGRESS

        errors: list[BaseException] = []
        error_messages: list[str] = []
        release_attempted = False
        release_succeeded = False
        close_attempted = True
        close_succeeded = False
        try:
            owns_mutex = adapter.owns_mutex
        except BaseException as error:
            errors.append(error)
            error_messages.append(f"mutex ownership check failed: {error}")
            owns_mutex = False

        if owns_mutex:
            release_attempted = True
            try:
                adapter.release()
            except BaseException as error:
                errors.append(error)
                error_messages.append(f"release failed: {error}")
            else:
                release_succeeded = True

        try:
            adapter.close()
        except BaseException as error:
            errors.append(error)
            error_messages.append(f"handle close failed: {error}")
        else:
            close_succeeded = True

        state = CleanupState.FAILED if errors else CleanupState.SUCCEEDED
        result = CleanupResult(
            state=state,
            release_attempted=release_attempted,
            release_succeeded=release_succeeded,
            close_attempted=close_attempted,
            close_succeeded=close_succeeded,
            errors=tuple(errors),
        )
        with self._lock:
            self._cleanup_result = result
            self._cleanup_state = result.state
            self._adapter = None
            if errors:
                self._final_cleanup_error = CoordinatorShutdownError(
                    "adapter cleanup failed: " + "; ".join(error_messages)
                )
        return result

    def _finish_owner_exit(
        self,
        cleanup_result: CleanupResult,
        final_state: CoordinatorState,
        *,
        owner_error: BaseException | None = None,
    ) -> None:
        shutdown_error: CoordinatorShutdownError | None = None
        with self._lock:
            if self._shutdown_outcome_reserved:
                return

            if cleanup_result.state is CleanupState.FAILED:
                shutdown_error = self._final_cleanup_error
                if not isinstance(shutdown_error, CoordinatorShutdownError):
                    shutdown_error = CoordinatorShutdownError(
                        "owner-thread cleanup failed"
                    )
                if owner_error is not None:
                    shutdown_error.__cause__ = owner_error
                self._state = CoordinatorState.SHUTDOWN_FAILED
            elif cleanup_result.state is not CleanupState.SUCCEEDED:
                shutdown_error = CoordinatorShutdownError(
                    "owner-thread cleanup did not reach a terminal success"
                )
                self._state = CoordinatorState.SHUTDOWN_FAILED
            elif owner_error is not None:
                shutdown_error = CoordinatorShutdownError(
                    f"owner thread exited unexpectedly: {owner_error}"
                )
                shutdown_error.__cause__ = owner_error
                self._state = CoordinatorState.SHUTDOWN_FAILED
            else:
                self._state = final_state

            self._shutdown_outcome_reserved = True

        if shutdown_error is None:
            self._publish_shutdown_result()
        else:
            self._publish_shutdown_exception(shutdown_error)

    def _publish_startup_result(self, outcome: MutexWaitOutcome) -> None:
        with self._lock:
            if not self._startup_outcome_reserved:
                raise CoordinatorStartupError("startup outcome was not reserved")
        if self._startup_future.done():
            raise CoordinatorStartupError("startup outcome was already published")
        try:
            self._startup_future.set_result(outcome)
        except BaseException:
            if not self._startup_future.done():
                raise

    def _publish_startup_exception(self, error: BaseException) -> None:
        with self._lock:
            if not self._startup_outcome_reserved:
                raise CoordinatorStartupError("startup outcome was not reserved")
        if self._startup_future.done():
            raise CoordinatorStartupError("startup outcome was already published")
        try:
            self._startup_future.set_exception(error)
        except BaseException:
            if not self._startup_future.done():
                raise

    def _publish_shutdown_result(self) -> None:
        with self._lock:
            if not self._shutdown_outcome_reserved:
                raise CoordinatorShutdownError("shutdown outcome was not reserved")
        if self._shutdown_future.done():
            raise CoordinatorShutdownError("shutdown outcome was already published")
        try:
            self._shutdown_future.set_result(None)
        except BaseException:
            if not self._shutdown_future.done():
                raise

    def _publish_shutdown_exception(self, error: BaseException) -> None:
        with self._lock:
            if not self._shutdown_outcome_reserved:
                raise CoordinatorShutdownError("shutdown outcome was not reserved")
        if self._shutdown_future.done():
            raise CoordinatorShutdownError("shutdown outcome was already published")
        try:
            self._shutdown_future.set_exception(error)
        except BaseException:
            if not self._shutdown_future.done():
                raise
