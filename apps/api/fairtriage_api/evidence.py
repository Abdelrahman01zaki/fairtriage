"""Read-only projection of the fixed FairTriage defense evidence bundle."""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
)

from ai_intelligence_lab.fairtriage.benchmark import grid
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    metric_by_name,
    paired_values,
)
from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
    ValidatedExperimentManifest,
    validate_experiment_manifest,
)
from ai_intelligence_lab.fairtriage.benchmark.records import generation_manifest
from ai_intelligence_lab.fairtriage.benchmark.runner import DEFAULT_HORIZON
from ai_intelligence_lab.fairtriage.benchmark.stats import paired_summary
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records_bytes
from fairtriage_api.errors import ApiError, ApiErrorCode
from fairtriage_api.settings import ApiSettings

EVIDENCE_ID = "defense-defense-2026"
SPECIFICATION_NAME = "b1_a2_w0"
SPECIFICATION_SHA256 = (
    "f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111"
)
POLICY_ORDER = ("greedy", "greedy_fifo")
EXPECTED_SEEDS = tuple(range(100))
EXPECTED_RECORD_COUNT = 200
EXPECTED_MANIFEST_SHA256 = (
    "f406aa2b959e8747e5a6f4901c41f14ec00b92932997bfff0dab9857ef31f151"
)
EXPECTED_RECORDS_SHA256 = (
    "311c5b8a8dc847887f6b502c82436955c4845a9c79c67953dde79756b0946a54"
)
EXPERIMENT_TIME_VALIDATOR_SHA256 = (
    "C5715B88FDF38F167A69E86A39B618CB4831301A87309EC314B307D273F84996"
)
RECORDED_REPOSITORY_REVISION = "de731b41688eb9c34ab1d82fc06a4d12ca1c80d4"
WORKTREE_QUALIFICATION = (
    "The manifest validator had uncommitted worktree changes at experiment time; "
    "this is not a clean-checkout run."
)
EXPECTED_TOTAL_WAIT_LINE = "b1_a2_w0 | 100 0.000 -0.000 0.000 0.070 0.070"


class _StrictResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ExperimentIdentity(_StrictResponse):
    evidence_id: Literal["defense-defense-2026"]
    workflow: Literal["base_grid"]
    specification_name: Literal["b1_a2_w0"]
    specification_sha256: StrictStr
    selected_policies: tuple[Literal["greedy"], Literal["greedy_fifo"]]
    seed_count: StrictInt
    completed_record_count: StrictInt
    completion_status: Literal["complete"]


class Provenance(_StrictResponse):
    repository_revision: StrictStr
    manifest_sha256: StrictStr
    records_sha256: StrictStr
    experiment_time_validator_sha256: StrictStr
    worktree_qualification: Literal["modified_worktree"]
    worktree_qualification_note: StrictStr
    synthetic_designation: Literal["synthetic"]


class RedServedComparison(_StrictResponse):
    metric_id: Literal["red_served"]
    state: Literal["insufficient_pairs"]
    valid_pair_count: StrictInt
    expected_pair_count: StrictInt
    minimum_valid_pair_count: StrictInt
    estimate: None = None
    confidence_interval: None = None
    explanation: StrictStr


class BootstrapMethod(_StrictResponse):
    method: Literal["percentile bootstrap of the mean paired difference"]
    confidence_level: StrictFloat
    resample_count: StrictInt
    deterministic_seed: StrictInt


class TotalWaitComparison(_StrictResponse):
    metric_id: Literal["total_wait"]
    state: Literal["exploratory"]
    valid_pair_count: StrictInt
    expected_pair_count: StrictInt
    minimum_valid_pair_count: StrictInt
    policy_order: tuple[Literal["greedy"], Literal["greedy_fifo"]]
    sign_convention: Literal["greedy - greedy_fifo"]
    mean_difference: StrictStr
    interval_lower: StrictStr
    interval_upper: StrictStr
    positive_difference_share: StrictStr
    negative_difference_share: StrictStr
    method: BootstrapMethod
    warning: StrictStr


class ExperimentScope(_StrictResponse):
    synthetic: StrictBool
    specification_count: StrictInt
    scenario_type: Literal["simultaneous_arrival_stress"]
    clinical_validation: Literal[False]
    real_world_effectiveness: Literal[False]
    policy_superiority_conclusion: Literal[False]
    limitations: tuple[StrictStr, ...]


class EvidenceResponse(_StrictResponse):
    status: Literal["complete"]
    experiment: ExperimentIdentity
    provenance: Provenance
    red_served: RedServedComparison
    total_wait: TotalWaitComparison
    scope: ExperimentScope


class EvidenceUnavailableResponse(_StrictResponse):
    evidence_id: Literal["defense-defense-2026"]
    status: Literal["unavailable"]
    code: Literal["evidence_unavailable"]
    message: Literal["The completed evidence is unavailable."]


@dataclass(frozen=True, slots=True)
class _EvidenceFiles:
    manifest: Path
    bundle_manifest: Path
    generation: Path
    records: Path
    status: Path
    paired_summary: Path


@dataclass(frozen=True, slots=True)
class EvidenceProfile:
    """Immutable verification contract for one independently registered evidence bundle."""

    evidence_id: str
    files: _EvidenceFiles
    expected_manifest_sha256: str | None
    expected_records_sha256: str | None
    repository_revision: str
    validator_source_sha256: str
    worktree_qualification: str
    specification_name: str
    specification_sha256: str
    policy_order: tuple[str, str]
    seeds: tuple[int, ...]
    record_count: int
    output_path: str
    minimum_valid_pair_count: int = 100
    red_valid_pair_count: int | None = None
    red_missing_pair_count: int | None = None
    expected_total_wait_line: str | None = None
    scenario_type: str = "simultaneous_arrival_stress"


@dataclass(frozen=True, slots=True)
class _EvidenceRegistration:
    files: _EvidenceFiles
    expected_manifest_sha256: str
    expected_records_sha256: str
    repository_revision: str
    validator_source_sha256: str
    worktree_qualification: str
    profile: EvidenceProfile | None = None


_BASELINE_EVIDENCE_FILES = _EvidenceFiles(
    manifest=Path("experiment.json"),
    bundle_manifest=Path("bundle") / "experiment.json",
    generation=Path("bundle") / "generation.jsonl",
    records=Path("bundle") / "records.jsonl",
    status=Path("bundle") / "status.json",
    paired_summary=Path("paired-summary.txt"),
)
_EVIDENCE_REGISTRY = MappingProxyType(
    {
        EVIDENCE_ID: _EvidenceRegistration(
            files=_BASELINE_EVIDENCE_FILES,
            expected_manifest_sha256=EXPECTED_MANIFEST_SHA256,
            expected_records_sha256=EXPECTED_RECORDS_SHA256,
            repository_revision=RECORDED_REPOSITORY_REVISION,
            validator_source_sha256=EXPERIMENT_TIME_VALIDATOR_SHA256,
            worktree_qualification=WORKTREE_QUALIFICATION,
        )
    }
)

_EXPECTED_BUNDLE_FILES = frozenset(
    {"experiment.json", "generation.jsonl", "records.jsonl", "status.json"}
)
_EXPECTED_BOOTSTRAP_DEFAULTS = {
    "resamples": 2000,
    "confidence": 0.95,
    "seed": 0,
}


class _EvidenceUnavailable(Exception):
    """Internal signal; callers receive only a safe, fixed response."""


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant: {value}")


def _is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction is not None and is_junction())


def _resolve_inside_root(root: Path, relative: Path) -> Path:
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise _EvidenceUnavailable

    current = root
    for part in relative.parts:
        current = current / part
        if _is_link_or_junction(current):
            raise _EvidenceUnavailable

    try:
        resolved = current.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        raise _EvidenceUnavailable from None
    return resolved


def _read_windows_fixed_file(root: Path, relative: Path) -> bytes:
    """Read through held, non-reparse directory handles on Windows."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _FileAttributeTagInfo(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    get_file_info = kernel32.GetFileInformationByHandleEx
    get_file_info.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
    )
    get_file_info.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    read_access = 0x80000000
    read_attributes = 0x00000080
    share_read = 0x00000001
    open_existing = 3
    open_reparse_point = 0x00200000
    backup_semantics = 0x02000000
    sequential_scan = 0x08000000
    invalid_handle = wintypes.HANDLE(-1).value
    held_directories: list[object] = []
    file_handle = invalid_handle

    def open_and_check(path: Path, *, directory: bool) -> object:
        flags = open_reparse_point | (
            backup_semantics if directory else sequential_scan
        )
        handle = create_file(
            str(path),
            read_attributes if directory else read_access,
            share_read,
            None,
            open_existing,
            flags,
            None,
        )
        if handle == invalid_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _FileAttributeTagInfo()
        if not get_file_info(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.WinError(ctypes.get_last_error())
            close_handle(handle)
            raise error
        is_directory = bool(info.attributes & 0x00000010)
        is_reparse_point = bool(info.attributes & 0x00000400)
        if is_reparse_point or is_directory != directory:
            close_handle(handle)
            raise OSError("evidence path contains a reparse point or wrong file type")
        return handle

    try:
        current = Path(root.anchor)
        held_directories.append(open_and_check(current, directory=True))
        for part in (*root.parts[1:], *relative.parts[:-1]):
            current = current / part
            held_directories.append(open_and_check(current, directory=True))

        file_handle = open_and_check(root.joinpath(relative), directory=False)
        descriptor = msvcrt.open_osfhandle(
            int(file_handle), os.O_RDONLY | getattr(os, "O_BINARY", 0)
        )
        file_handle = invalid_handle
        with os.fdopen(descriptor, "rb") as handle:
            return handle.read()
    finally:
        if file_handle != invalid_handle:
            close_handle(file_handle)
        for handle in reversed(held_directories):
            close_handle(handle)


def _read_fixed_file(root: Path, relative: Path) -> bytes:
    path = _resolve_inside_root(root, relative)
    try:
        if os.name == "nt":
            _resolve_inside_root(root, relative)
            return _read_windows_fixed_file(root, relative)
        if not path.is_file():
            raise _EvidenceUnavailable

        nofollow = getattr(os, "O_NOFOLLOW", 0)
        directory = getattr(os, "O_DIRECTORY", 0)
        if (
            os.name == "posix"
            and nofollow
            and directory
            and os.open in os.supports_dir_fd
        ):
            directory_flags = os.O_RDONLY | directory | nofollow
            descriptors = [os.open(root.anchor, directory_flags)]
            try:
                components = (*root.parts[1:], *relative.parts[:-1])
                for part in components:
                    descriptors.append(
                        os.open(part, directory_flags, dir_fd=descriptors[-1])
                    )
                descriptor = os.open(
                    relative.parts[-1],
                    os.O_RDONLY | nofollow,
                    dir_fd=descriptors[-1],
                )
                try:
                    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                        raise _EvidenceUnavailable
                    with os.fdopen(descriptor, "rb") as handle:
                        descriptor = -1
                        return handle.read()
                finally:
                    if descriptor >= 0:
                        os.close(descriptor)
            finally:
                for directory_descriptor in reversed(descriptors):
                    os.close(directory_descriptor)

        # On platforms without dir_fd/O_NOFOLLOW, repeat component validation
        # immediately before the final no-follow open when that flag is available.
        _resolve_inside_root(root, relative)
        descriptor = os.open(path, os.O_RDONLY | nofollow)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise _EvidenceUnavailable
            with os.fdopen(descriptor, "rb") as handle:
                descriptor = -1
                return handle.read()
        finally:
            if descriptor >= 0:
                os.close(descriptor)
    except (OSError, RuntimeError, ValueError):
        raise _EvidenceUnavailable from None


def _read_fixed_directory(root: Path, relative: Path) -> Path:
    path = _resolve_inside_root(root, relative)
    if not path.is_dir():
        raise _EvidenceUnavailable
    return path


def _decode_json(data: bytes) -> object:
    try:
        return json.loads(
            data.decode("utf-8"),
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise _EvidenceUnavailable from None


def _normalize_output_path(path: Path) -> str:
    normalized = PurePosixPath(str(path).replace("\\", "/"))
    if normalized.is_absolute() or ".." in normalized.parts:
        raise _EvidenceUnavailable
    return normalized.as_posix()


def _manifest_signature(manifest: ValidatedExperimentManifest) -> tuple[object, ...]:
    return (
        manifest.workflow,
        tuple((name, spec_hash) for name, _spec, spec_hash in manifest.selected_specs),
        manifest.seeds,
        manifest.policies,
        manifest.generation.as_dict(),
        manifest.horizon,
        manifest.stay_minutes,
        _normalize_output_path(manifest.output),
    )


def _decode_summary(data: bytes) -> str:
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
        elif b"\x00" in data[:64]:
            even_nulls = data[:64:2].count(0)
            odd_nulls = data[1:64:2].count(0)
            encoding = "utf-16-be" if even_nulls > odd_nulls else "utf-16-le"
            text = data.decode(encoding)
        else:
            text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _EvidenceUnavailable from None
    return text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def _verify_bootstrap_defaults() -> None:
    parameters = inspect.signature(paired_summary).parameters
    for name, expected in _EXPECTED_BOOTSTRAP_DEFAULTS.items():
        if name not in parameters or parameters[name].default != expected:
            raise _EvidenceUnavailable


def _verify_manifest_pair(
    manifest_bytes: bytes,
    bundle_manifest_bytes: bytes,
) -> ValidatedExperimentManifest:
    manifest = validate_experiment_manifest(_decode_json(manifest_bytes))
    bundle_manifest = validate_experiment_manifest(_decode_json(bundle_manifest_bytes))
    if _manifest_signature(manifest) != _manifest_signature(bundle_manifest):
        raise _EvidenceUnavailable
    if _normalize_output_path(manifest.output) != "defense-evidence/bundle":
        raise _EvidenceUnavailable
    if (
        manifest.workflow != "base_grid"
        or tuple(name for name, _spec, _hash in manifest.selected_specs)
        != (SPECIFICATION_NAME,)
        or manifest.selected_specs[0][2] != SPECIFICATION_SHA256
        or manifest.seeds != EXPECTED_SEEDS
        or manifest.policies != POLICY_ORDER
        or manifest.generation.mode != "probabilistic"
        or manifest.horizon != DEFAULT_HORIZON
        or manifest.stay_minutes is not None
    ):
        raise _EvidenceUnavailable
    return manifest


def _verify_generation(
    data: bytes,
    manifest: ValidatedExperimentManifest,
) -> None:
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise _EvidenceUnavailable from None
    if len(lines) != len(EXPECTED_SEEDS):
        raise _EvidenceUnavailable

    spec = manifest.selected_specs[0][1]
    for seed, line in zip(EXPECTED_SEEDS, lines, strict=True):
        row = _decode_json(line.encode("utf-8"))
        expected = generation_manifest(
            SPECIFICATION_NAME,
            spec,
            seed,
            fixed_quotas=None,
        )
        if row != expected:
            raise _EvidenceUnavailable


def _verify_status(data: bytes, record_count: int) -> None:
    status = _decode_json(data)
    if not isinstance(status, dict):
        raise _EvidenceUnavailable
    if (
        status.get("status") != "complete"
        or status.get("record_count") != record_count
        or status.get("git_revision") != RECORDED_REPOSITORY_REVISION
    ):
        raise _EvidenceUnavailable


def _summary_response_for_profile(
    settings: ApiSettings,
    registration: _EvidenceRegistration,
) -> EvidenceResponse:
    """Verify and project a non-baseline evidence profile without baseline constants."""
    profile = registration.profile
    if profile is None:
        raise _EvidenceUnavailable
    if settings.evidence_root is None:
        raise _EvidenceUnavailable

    try:
        root = Path(settings.evidence_root).resolve(strict=True)
        if not root.is_dir():
            raise _EvidenceUnavailable
        manifest_bytes = _read_fixed_file(root, profile.files.manifest)
        bundle_manifest_bytes = _read_fixed_file(root, profile.files.bundle_manifest)
        generation_bytes = _read_fixed_file(root, profile.files.generation)
        records_path = _resolve_inside_root(root, profile.files.records)
        records_bytes = _read_fixed_file(root, profile.files.records)
        status_bytes = _read_fixed_file(root, profile.files.status)
        paired_summary_bytes = _read_fixed_file(root, profile.files.paired_summary)
        bundle_path = _read_fixed_directory(root, Path("bundle"))
    except (OSError, RuntimeError, ValueError):
        raise _EvidenceUnavailable from None

    if profile.expected_manifest_sha256 is not None:
        if (
            hashlib.sha256(manifest_bytes).hexdigest()
            != profile.expected_manifest_sha256
        ):
            raise _EvidenceUnavailable
    if profile.expected_records_sha256 is not None:
        if hashlib.sha256(records_bytes).hexdigest() != profile.expected_records_sha256:
            raise _EvidenceUnavailable

    bundle_file_names = {item.name for item in bundle_path.iterdir()}
    if bundle_file_names != _EXPECTED_BUNDLE_FILES:
        raise _EvidenceUnavailable

    manifest = validate_experiment_manifest(_decode_json(manifest_bytes))
    bundle_manifest = validate_experiment_manifest(_decode_json(bundle_manifest_bytes))
    if _manifest_signature(manifest) != _manifest_signature(bundle_manifest):
        raise _EvidenceUnavailable
    if _normalize_output_path(manifest.output) != profile.output_path:
        raise _EvidenceUnavailable
    if (
        manifest.workflow != "base_grid"
        or tuple(name for name, _spec, _hash in manifest.selected_specs)
        != (profile.specification_name,)
        or manifest.selected_specs[0][2] != profile.specification_sha256
        or manifest.seeds != profile.seeds
        or manifest.policies != profile.policy_order
        or manifest.generation.mode != "probabilistic"
        or manifest.horizon != DEFAULT_HORIZON
        or manifest.stay_minutes is not None
    ):
        raise _EvidenceUnavailable

    try:
        lines = generation_bytes.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise _EvidenceUnavailable from None
    if len(lines) != len(profile.seeds):
        raise _EvidenceUnavailable
    spec = manifest.selected_specs[0][1]
    for seed, line in zip(profile.seeds, lines, strict=True):
        row = _decode_json(line.encode("utf-8"))
        expected = generation_manifest(
            profile.specification_name,
            spec,
            seed,
            fixed_quotas=None,
        )
        if row != expected:
            raise _EvidenceUnavailable

    if records_path.parent != bundle_path:
        raise _EvidenceUnavailable
    try:
        records = read_records_bytes(records_bytes, source=str(records_path))
    except (OSError, ValueError, TypeError, KeyError):
        raise _EvidenceUnavailable from None
    if len(records) != profile.record_count:
        raise _EvidenceUnavailable

    expected_pairs = {
        (seed, policy) for seed in profile.seeds for policy in profile.policy_order
    }
    actual_pairs: set[tuple[int, str]] = set()
    for record in records:
        pair = (record.seed, record.policy_name)
        if pair in actual_pairs:
            raise _EvidenceUnavailable
        actual_pairs.add(pair)
        if (
            record.spec_name != profile.specification_name
            or record.spec_hash != profile.specification_sha256
            or record.seed not in profile.seeds
            or record.policy_name not in profile.policy_order
            or record.served + record.unserved_total != 12
        ):
            raise _EvidenceUnavailable
    if actual_pairs != expected_pairs:
        raise _EvidenceUnavailable

    status = _decode_json(status_bytes)
    if not isinstance(status, dict):
        raise _EvidenceUnavailable
    if (
        status.get("status") != "complete"
        or status.get("record_count") != profile.record_count
        or status.get("git_revision") != profile.repository_revision
    ):
        raise _EvidenceUnavailable

    _verify_bootstrap_defaults()
    red_rows = grid.summarize(
        records,
        min_pairs=profile.minimum_valid_pair_count,
        metric="red_served",
        expected_seeds=profile.seeds,
    )
    total_rows = grid.summarize(
        records,
        min_pairs=profile.minimum_valid_pair_count,
        metric="total_wait",
        expected_seeds=profile.seeds,
    )
    red = next(
        (row for row in red_rows if row.cell == profile.specification_name), None
    )
    total = next(
        (row for row in total_rows if row.cell == profile.specification_name), None
    )
    if red is None or total is None or red.coverage is None:
        raise _EvidenceUnavailable

    red_valid = red.coverage.valid_metric_pairs
    red_missing = red.coverage.missing_metric_both
    if (
        profile.red_valid_pair_count is not None
        and red_valid != profile.red_valid_pair_count
    ):
        raise _EvidenceUnavailable
    if (
        profile.red_missing_pair_count is not None
        and red_missing != profile.red_missing_pair_count
    ):
        raise _EvidenceUnavailable
    if red_missing and red.status != "insufficient_pairs":
        raise _EvidenceUnavailable

    if profile.expected_total_wait_line is not None:
        total_table = grid.format_table((total,))
        if len(total_table.splitlines()) != 2:
            raise _EvidenceUnavailable
        if total_table.splitlines()[1] != profile.expected_total_wait_line:
            raise _EvidenceUnavailable
    if total.summary is None:
        raise _EvidenceUnavailable

    _red_values = paired_values(
        records,
        profile.specification_name,
        profile.policy_order[0],
        profile.policy_order[1],
        metric_by_name("red_served"),
    )
    missing_red_seeds: set[int] = set()
    for seed in profile.seeds:
        seed_records = tuple(record for record in records if record.seed == seed)
        if all(
            not any(category.category.name == "RED" for category in record.categories)
            for record in seed_records
        ):
            seed_values = paired_values(
                seed_records,
                profile.specification_name,
                profile.policy_order[0],
                profile.policy_order[1],
                metric_by_name("red_served"),
            )
            if seed_values != [(None, None)]:
                raise _EvidenceUnavailable
            missing_red_seeds.add(seed)
    if profile.red_missing_pair_count is not None:
        if len(missing_red_seeds) != profile.red_missing_pair_count:
            raise _EvidenceUnavailable

    if profile.expected_total_wait_line is not None:
        if _decode_summary(paired_summary_bytes) != grid.format_table(red_rows):
            raise _EvidenceUnavailable

    total_summary = total.summary
    return EvidenceResponse(
        status="complete",
        experiment=ExperimentIdentity(
            evidence_id=profile.evidence_id,
            workflow="base_grid",
            specification_name=profile.specification_name,
            specification_sha256=profile.specification_sha256,
            selected_policies=(profile.policy_order[0], profile.policy_order[1]),
            seed_count=len(profile.seeds),
            completed_record_count=len(records),
            completion_status="complete",
        ),
        provenance=Provenance(
            repository_revision=profile.repository_revision,
            manifest_sha256=profile.expected_manifest_sha256
            or hashlib.sha256(manifest_bytes).hexdigest(),
            records_sha256=profile.expected_records_sha256
            or hashlib.sha256(records_bytes).hexdigest(),
            experiment_time_validator_sha256=profile.validator_source_sha256,
            worktree_qualification="modified_worktree",
            worktree_qualification_note=profile.worktree_qualification,
            synthetic_designation="synthetic",
        ),
        red_served=RedServedComparison(
            metric_id="red_served",
            state="insufficient_pairs",
            valid_pair_count=red_valid,
            expected_pair_count=len(profile.seeds),
            minimum_valid_pair_count=profile.minimum_valid_pair_count,
            explanation=(
                "Missing RED observations remain unavailable. No estimate or "
                "confidence interval is available."
            ),
        ),
        total_wait=TotalWaitComparison(
            metric_id="total_wait",
            state="exploratory",
            valid_pair_count=total_summary.n,
            expected_pair_count=len(profile.seeds),
            minimum_valid_pair_count=profile.minimum_valid_pair_count,
            policy_order=profile.policy_order,
            sign_convention="greedy - greedy_fifo",
            mean_difference=f"{total_summary.mean:.3f}",
            interval_lower=f"{total_summary.low:.3f}",
            interval_upper=f"{total_summary.high:.3f}",
            positive_difference_share=f"{total_summary.share_positive:.3f}",
            negative_difference_share=f"{total_summary.share_negative:.3f}",
            method=BootstrapMethod(
                method="percentile bootstrap of the mean paired difference",
                confidence_level=0.95,
                resample_count=2000,
                deterministic_seed=0,
            ),
            warning=(
                "Exploratory, not confirmatory, evidence from a synthetic "
                "specification; no policy-superiority conclusion is established."
            ),
        ),
        scope=ExperimentScope(
            synthetic=True,
            specification_count=1,
            scenario_type="simultaneous_arrival_stress",
            clinical_validation=False,
            real_world_effectiveness=False,
            policy_superiority_conclusion=False,
            limitations=(
                "Synthetic specification only.",
                "No clinical validation.",
                "No real-world effectiveness claim.",
                "No policy-superiority conclusion.",
            ),
        ),
    )


def _summary_response(
    settings: ApiSettings,
    registration: _EvidenceRegistration,
) -> EvidenceResponse:
    if settings.evidence_root is None:
        raise _EvidenceUnavailable
    try:
        root = Path(settings.evidence_root).resolve(strict=True)
        if not root.is_dir():
            raise _EvidenceUnavailable
        manifest_bytes = _read_fixed_file(root, registration.files.manifest)
        bundle_manifest_bytes = _read_fixed_file(
            root, registration.files.bundle_manifest
        )
        generation_bytes = _read_fixed_file(root, registration.files.generation)
        records_path = _resolve_inside_root(root, registration.files.records)
        records_bytes = _read_fixed_file(root, registration.files.records)
        status_bytes = _read_fixed_file(root, registration.files.status)
        paired_summary_bytes = _read_fixed_file(root, registration.files.paired_summary)
        bundle_path = _read_fixed_directory(root, Path("bundle"))
    except (OSError, RuntimeError, ValueError):
        raise _EvidenceUnavailable from None

    if (
        hashlib.sha256(manifest_bytes).hexdigest()
        != registration.expected_manifest_sha256
    ):
        raise _EvidenceUnavailable
    if (
        hashlib.sha256(records_bytes).hexdigest()
        != registration.expected_records_sha256
    ):
        raise _EvidenceUnavailable
    bundle_file_names = {item.name for item in bundle_path.iterdir()}
    if bundle_file_names != _EXPECTED_BUNDLE_FILES:
        raise _EvidenceUnavailable

    manifest = _verify_manifest_pair(manifest_bytes, bundle_manifest_bytes)
    _verify_generation(generation_bytes, manifest)
    if records_path.parent != bundle_path:
        raise _EvidenceUnavailable

    try:
        records = read_records_bytes(records_bytes, source=str(records_path))
    except (OSError, ValueError, TypeError, KeyError):
        raise _EvidenceUnavailable from None
    if len(records) != EXPECTED_RECORD_COUNT:
        raise _EvidenceUnavailable

    expected_pairs = {
        (seed, policy) for seed in EXPECTED_SEEDS for policy in POLICY_ORDER
    }
    actual_pairs: set[tuple[int, str]] = set()
    for record in records:
        pair = (record.seed, record.policy_name)
        if pair in actual_pairs:
            raise _EvidenceUnavailable
        actual_pairs.add(pair)
        if (
            record.spec_name != SPECIFICATION_NAME
            or record.spec_hash != SPECIFICATION_SHA256
            or record.seed not in EXPECTED_SEEDS
            or record.policy_name not in POLICY_ORDER
            or record.served + record.unserved_total != 12
        ):
            raise _EvidenceUnavailable
    if actual_pairs != expected_pairs:
        raise _EvidenceUnavailable
    _verify_status(status_bytes, len(records))
    _verify_bootstrap_defaults()

    red_rows = grid.summarize(
        records,
        min_pairs=100,
        metric="red_served",
        expected_seeds=EXPECTED_SEEDS,
    )
    total_rows = grid.summarize(
        records,
        min_pairs=100,
        metric="total_wait",
        expected_seeds=EXPECTED_SEEDS,
    )
    red = next((row for row in red_rows if row.cell == SPECIFICATION_NAME), None)
    total = next((row for row in total_rows if row.cell == SPECIFICATION_NAME), None)
    if red is None or total is None or red.coverage is None or total.summary is None:
        raise _EvidenceUnavailable
    if (
        red.status != "insufficient_pairs"
        or red.coverage.expected_pairs != 100
        or red.coverage.complete_record_pairs != 100
        or red.coverage.valid_metric_pairs != 96
        or red.coverage.missing_metric_both != 4
        or red.coverage.missing_metric_first != 0
        or red.coverage.missing_metric_second != 0
        or red.coverage.invalid_metric_pairs != 0
        or total.status != "available"
        or total.coverage is None
        or total.coverage.expected_pairs != 100
        or total.coverage.valid_metric_pairs != 100
        or total.summary.n != 100
    ):
        raise _EvidenceUnavailable

    red_metric = metric_by_name("red_served")
    red_values = paired_values(
        records,
        SPECIFICATION_NAME,
        POLICY_ORDER[0],
        POLICY_ORDER[1],
        red_metric,
    )
    if sum(left is None and right is None for left, right in red_values) != 4:
        raise _EvidenceUnavailable
    if any((left is None) != (right is None) for left, right in red_values):
        raise _EvidenceUnavailable

    unavailable_red_seeds: set[int] = set()
    for seed in EXPECTED_SEEDS:
        seed_records = tuple(record for record in records if record.seed == seed)
        if len(seed_records) != len(POLICY_ORDER):
            raise _EvidenceUnavailable
        if all(
            not any(category.category.name == "RED" for category in record.categories)
            for record in seed_records
        ):
            seed_values = paired_values(
                seed_records,
                SPECIFICATION_NAME,
                POLICY_ORDER[0],
                POLICY_ORDER[1],
                red_metric,
            )
            if seed_values != [(None, None)]:
                raise _EvidenceUnavailable
            unavailable_red_seeds.add(seed)
    if len(unavailable_red_seeds) != 4:
        raise _EvidenceUnavailable

    total_table = grid.format_table((total,))
    total_lines = total_table.splitlines()
    if len(total_lines) != 2 or total_lines[1] != EXPECTED_TOTAL_WAIT_LINE:
        raise _EvidenceUnavailable
    if _decode_summary(paired_summary_bytes) != grid.format_table(red_rows):
        raise _EvidenceUnavailable

    total_summary = total.summary
    return EvidenceResponse(
        status="complete",
        experiment=ExperimentIdentity(
            evidence_id=EVIDENCE_ID,
            workflow=manifest.workflow,
            specification_name=SPECIFICATION_NAME,
            specification_sha256=SPECIFICATION_SHA256,
            selected_policies=(POLICY_ORDER[0], POLICY_ORDER[1]),
            seed_count=len(manifest.seeds),
            completed_record_count=len(records),
            completion_status="complete",
        ),
        provenance=Provenance(
            repository_revision=registration.repository_revision,
            manifest_sha256=registration.expected_manifest_sha256,
            records_sha256=registration.expected_records_sha256,
            experiment_time_validator_sha256=registration.validator_source_sha256,
            worktree_qualification="modified_worktree",
            worktree_qualification_note=registration.worktree_qualification,
            synthetic_designation="synthetic",
        ),
        red_served=RedServedComparison(
            metric_id="red_served",
            state="insufficient_pairs",
            valid_pair_count=red.coverage.valid_metric_pairs,
            expected_pair_count=red.coverage.expected_pairs,
            minimum_valid_pair_count=100,
            explanation=(
                "The RED category was absent in four generated scenarios, making "
                "RED served fraction undefined for those pairs. No estimate or "
                "confidence interval is available."
            ),
        ),
        total_wait=TotalWaitComparison(
            metric_id="total_wait",
            state="exploratory",
            valid_pair_count=total_summary.n,
            expected_pair_count=100,
            minimum_valid_pair_count=100,
            policy_order=(POLICY_ORDER[0], POLICY_ORDER[1]),
            sign_convention="greedy - greedy_fifo",
            mean_difference=f"{total_summary.mean:.3f}",
            interval_lower=f"{total_summary.low:.3f}",
            interval_upper=f"{total_summary.high:.3f}",
            positive_difference_share=f"{total_summary.share_positive:.3f}",
            negative_difference_share=f"{total_summary.share_negative:.3f}",
            method=BootstrapMethod(
                method="percentile bootstrap of the mean paired difference",
                confidence_level=0.95,
                resample_count=2000,
                deterministic_seed=0,
            ),
            warning=(
                "Exploratory, not confirmatory, evidence from one synthetic "
                "specification; the rounded interval does not establish exact "
                "equality or policy superiority."
            ),
        ),
        scope=ExperimentScope(
            synthetic=True,
            specification_count=1,
            scenario_type="simultaneous_arrival_stress",
            clinical_validation=False,
            real_world_effectiveness=False,
            policy_superiority_conclusion=False,
            limitations=(
                "One synthetic specification only.",
                "Simultaneous-arrival stress scenario.",
                "No clinical validation.",
                "No real-world effectiveness claim.",
                "No policy-superiority conclusion.",
            ),
        ),
    )


def _validate_evidence_files(files: object) -> _EvidenceFiles:
    if type(files) is not _EvidenceFiles:
        raise ValueError("evidence files are malformed")
    paths = (
        files.manifest,
        files.bundle_manifest,
        files.generation,
        files.records,
        files.status,
        files.paired_summary,
    )
    if any(
        not isinstance(path, Path)
        or not path.parts
        or path.is_absolute()
        or bool(path.drive)
        or any(part in {".", ".."} for part in path.parts)
        for path in paths
    ):
        raise ValueError("evidence file paths must be distinct safe relative paths")
    if len(set(paths)) != len(paths):
        raise ValueError("evidence file paths must be distinct safe relative paths")
    return files


def _validate_profile(profile: EvidenceProfile, key: str) -> None:
    if type(profile) is not EvidenceProfile:
        raise ValueError("evidence registration profile is malformed")
    if type(profile.evidence_id) is not str or profile.evidence_id != EVIDENCE_ID:
        raise ValueError("evidence profile ID is unsupported")
    if key != profile.evidence_id:
        raise ValueError("evidence registry key and profile ID must match")
    _validate_evidence_files(profile.files)

    if (
        type(profile.seeds) is not tuple
        or not profile.seeds
        or any(type(seed) is not int or seed < 0 for seed in profile.seeds)
        or len(set(profile.seeds)) != len(profile.seeds)
    ):
        raise ValueError("evidence profile seeds are malformed")
    if type(profile.policy_order) is not tuple or profile.policy_order != POLICY_ORDER:
        raise ValueError("evidence profile policy order is malformed")
    if type(profile.record_count) is not int or profile.record_count != len(
        profile.seeds
    ) * len(profile.policy_order):
        raise ValueError("evidence profile record count is inconsistent")
    if (
        type(profile.output_path) is not str
        or not profile.output_path
        or "\\" in profile.output_path
    ):
        raise ValueError("evidence profile output path is malformed")
    normalized_output = PurePosixPath(profile.output_path)
    if (
        normalized_output.is_absolute()
        or ".." in normalized_output.parts
        or normalized_output.as_posix() != profile.output_path
        or profile.output_path == "."
    ):
        raise ValueError("evidence profile output path is malformed")
    if not _is_sha256_digest(profile.expected_manifest_sha256):
        raise ValueError("evidence profile manifest hash is malformed")
    if not _is_sha256_digest(profile.expected_records_sha256):
        raise ValueError("evidence profile records hash is malformed")
    if not _is_sha256_digest(profile.specification_sha256):
        raise ValueError("evidence profile specification hash is malformed")
    if profile.specification_name != SPECIFICATION_NAME:
        raise ValueError("evidence profile specification name is unsupported")
    if not all(
        type(value) is str and value.strip()
        for value in (
            profile.repository_revision,
            profile.validator_source_sha256,
            profile.worktree_qualification,
        )
    ):
        raise ValueError("evidence profile provenance is malformed")
    if not _is_sha256_digest(profile.validator_source_sha256):
        raise ValueError("evidence profile validator source hash is malformed")
    if profile.scenario_type != "simultaneous_arrival_stress":
        raise ValueError("evidence profile scenario type is unsupported")
    if type(
        profile.minimum_valid_pair_count
    ) is not int or not 1 <= profile.minimum_valid_pair_count <= len(profile.seeds):
        raise ValueError("evidence profile minimum pair count is malformed")
    for field_name, value in (
        ("RED valid pair count", profile.red_valid_pair_count),
        ("RED missing pair count", profile.red_missing_pair_count),
    ):
        if value is not None and (
            type(value) is not int or not 0 <= value <= len(profile.seeds)
        ):
            raise ValueError(f"evidence profile {field_name} is malformed")
    if profile.expected_total_wait_line is not None and (
        type(profile.expected_total_wait_line) is not str
        or not profile.expected_total_wait_line
    ):
        raise ValueError("evidence profile total-wait line is malformed")
    if type(profile.scenario_type) is not str or not profile.scenario_type.strip():
        raise ValueError("evidence profile scenario type is malformed")


def _validate_baseline_registration(
    key: str,
    registration: _EvidenceRegistration,
) -> None:
    baseline = _EVIDENCE_REGISTRY[EVIDENCE_ID]
    if key != EVIDENCE_ID:
        raise ValueError("profile-less evidence registration must use the baseline ID")
    if registration is not baseline:
        raise ValueError(
            "profile-less evidence registration is not the approved baseline"
        )
    if (
        registration.files != _BASELINE_EVIDENCE_FILES
        or registration.expected_manifest_sha256 != EXPECTED_MANIFEST_SHA256
        or registration.expected_records_sha256 != EXPECTED_RECORDS_SHA256
        or registration.repository_revision != RECORDED_REPOSITORY_REVISION
        or registration.validator_source_sha256 != EXPERIMENT_TIME_VALIDATOR_SHA256
        or registration.worktree_qualification != WORKTREE_QUALIFICATION
        or registration.profile is not None
    ):
        raise ValueError(
            "baseline evidence registration does not match trusted constants"
        )


def _validate_evidence_registry(
    registry: Mapping[str, _EvidenceRegistration],
) -> Mapping[str, _EvidenceRegistration]:
    if not isinstance(registry, Mapping):
        raise ValueError("evidence registry must be a mapping")
    validated: dict[str, _EvidenceRegistration] = {}
    for key, registration in registry.items():
        if type(key) is not str or not key:
            raise ValueError("evidence registry keys must be non-empty strings")
        if type(registration) is not _EvidenceRegistration:
            raise ValueError("evidence registry values must be registrations")
        profile = registration.profile
        if profile is None:
            _validate_baseline_registration(key, registration)
        else:
            if type(profile) is not EvidenceProfile:
                raise ValueError("evidence registration profile is malformed")
            _validate_profile(profile, key)
            _validate_evidence_files(registration.files)
            if not _is_sha256_digest(registration.expected_manifest_sha256):
                raise ValueError("evidence registration manifest hash is malformed")
            if not _is_sha256_digest(registration.expected_records_sha256):
                raise ValueError("evidence registration records hash is malformed")
            if registration.files != profile.files:
                raise ValueError("evidence files registration is inconsistent")
            if (
                registration.expected_manifest_sha256
                != profile.expected_manifest_sha256
            ):
                raise ValueError("manifest hash registration is inconsistent")
            if registration.expected_records_sha256 != profile.expected_records_sha256:
                raise ValueError("records hash registration is inconsistent")
            if registration.repository_revision != profile.repository_revision:
                raise ValueError("repository revision registration is inconsistent")
            if registration.validator_source_sha256 != profile.validator_source_sha256:
                raise ValueError("validator source hash registration is inconsistent")
            if registration.worktree_qualification != profile.worktree_qualification:
                raise ValueError("worktree qualification registration is inconsistent")
        validated[key] = registration
    return MappingProxyType(validated)


def _is_sha256_digest(value: str | None) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdefABCDEF" for character in value)
    )


def create_evidence_router(
    settings: ApiSettings,
    registry: Mapping[str, _EvidenceRegistration] | None = None,
) -> APIRouter:
    if registry is not None:
        registrations = _validate_evidence_registry(registry)
    else:
        registrations = _validate_evidence_registry(_EVIDENCE_REGISTRY)

    router = APIRouter(prefix="/evidence", tags=["evidence"])

    @router.get(
        "/{evidence_id}",
        response_model=EvidenceResponse | EvidenceUnavailableResponse,
        responses={503: {"model": EvidenceUnavailableResponse}},
    )
    def get_evidence(evidence_id: str) -> EvidenceResponse | JSONResponse:
        registration = registrations.get(evidence_id)
        if registration is None:
            raise ApiError(ApiErrorCode.UNKNOWN_ARTIFACT)
        try:
            if registration.profile is not None:
                return _summary_response_for_profile(settings, registration)
            return _summary_response(settings, registration)
        except Exception:
            unavailable = EvidenceUnavailableResponse(
                evidence_id=EVIDENCE_ID,
                status="unavailable",
                code="evidence_unavailable",
                message="The completed evidence is unavailable.",
            )
            return JSONResponse(
                status_code=503,
                content=unavailable.model_dump(mode="json"),
            )

    return router
