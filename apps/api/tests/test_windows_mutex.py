from __future__ import annotations

from fairtriage_api.windows_mutex import (
    MUTEX_PREFIX,
    OWNER_ACCESS,
    WAITER_ACCESS,
    DirectoryIdentity,
)


def test_owner_and_waiter_access_masks_are_minimal() -> None:
    assert OWNER_ACCESS == 0x00100001
    assert WAITER_ACCESS == 0x00100000


def test_mutex_name_is_deterministic_bounded_and_non_path_bearing() -> None:
    identity = DirectoryIdentity(
        final_path=r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\FairTriage\State",
        volume_guid="12345678-1234-1234-1234-123456789abc",
        volume_serial=0x123456789ABCDEF0,
        file_id=bytes(range(16)),
    )

    name = identity.mutex_name()

    assert name == identity.mutex_name()
    assert name.startswith(MUTEX_PREFIX)
    assert len(name) <= 128
    assert identity.final_path not in name


def test_mutex_name_ignores_final_path_representation() -> None:
    first = DirectoryIdentity(
        final_path=r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\State",
        volume_guid="12345678-1234-1234-1234-123456789abc",
        volume_serial=1,
        file_id=b"a" * 16,
    )
    alias = DirectoryIdentity(
        final_path=r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\Alias\State",
        volume_guid="12345678-1234-1234-1234-123456789abc",
        volume_serial=1,
        file_id=b"a" * 16,
    )

    assert first.mutex_name() == alias.mutex_name()


def test_mutex_name_is_stable_for_same_identity_at_different_canonical_paths() -> None:
    first = DirectoryIdentity(
        final_path=r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\StateA",
        volume_guid="12345678-1234-1234-1234-123456789abc",
        volume_serial=1,
        file_id=b"a" * 16,
    )
    different_file = DirectoryIdentity(
        final_path=r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\StateB",
        volume_guid="12345678-1234-1234-1234-123456789abc",
        volume_serial=1,
        file_id=b"b" * 16,
    )
    different_volume = DirectoryIdentity(
        final_path=r"\\?\Volume{abcdefab-1234-1234-1234-123456789abc}\StateA",
        volume_guid="abcdefab-1234-1234-1234-123456789abc",
        volume_serial=1,
        file_id=b"a" * 16,
    )
    moved_directory = DirectoryIdentity(
        final_path=r"\\?\Volume{12345678-1234-1234-1234-123456789abc}\MovedState",
        volume_guid="12345678-1234-1234-1234-123456789abc",
        volume_serial=1,
        file_id=b"a" * 16,
    )

    assert first.mutex_name() != different_file.mutex_name()
    assert first.mutex_name() != different_volume.mutex_name()
    assert first.mutex_name() == moved_directory.mutex_name()
