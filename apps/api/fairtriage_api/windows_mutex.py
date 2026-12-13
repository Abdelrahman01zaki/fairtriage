"""Windows named-mutex ownership and application-state identity adapter.

All Windows handles created here are thread-affine by contract: the caller must
bind this adapter to the dedicated coordinator thread before using it, and that
same thread must acquire, wait, release, revalidate, and close its handles.
"""

from __future__ import annotations

import ctypes
import hashlib
import ntpath
import os
import re
import threading
from ctypes import wintypes
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Final

OWNER_ACCESS: Final[int] = 0x00100001  # SYNCHRONIZE | MUTEX_MODIFY_STATE
WAITER_ACCESS: Final[int] = 0x00100000  # SYNCHRONIZE only
READ_CONTROL: Final[int] = 0x00020000
# The account DACL includes READ_CONTROL so the existing-object ACL query can inspect
# a pre-existing mutex's security descriptor. Runtime owner and waiter handles still
# request OWNER_ACCESS and WAITER_ACCESS respectively.
# A SID DACL does not distinguish same-account owner and waiter processes.
ACCOUNT_DACL_ACCESS: Final[int] = OWNER_ACCESS | READ_CONTROL
MUTEX_PREFIX: Final[str] = r"Local\FairTriage-Coordinator-v1-"
WAIT_OBJECT_0: Final[int] = 0x00000000
WAIT_ABANDONED: Final[int] = 0x00000080
WAIT_TIMEOUT: Final[int] = 0x00000102
WAIT_FAILED: Final[int] = 0xFFFFFFFF
ERROR_ALREADY_EXISTS: Final[int] = 183
ERROR_INSUFFICIENT_BUFFER: Final[int] = 122
INVALID_HANDLE_VALUE: Final[int] = ctypes.c_void_p(-1).value


class MutexWaitOutcome(str, Enum):
    CLEAN = "clean_acquired"
    ABANDONED = "abandoned_acquired"
    TIMEOUT = "timeout"


class WindowsMutexError(RuntimeError):
    """A Windows API or identity-validation failure; contains no path data."""

    def __init__(self, operation: str, winerror: int | None = None) -> None:
        self.operation = operation
        self.winerror = winerror
        suffix = "" if winerror is None else f" (winerror={winerror})"
        super().__init__(f"Windows coordinator operation failed: {operation}{suffix}")


@dataclass(frozen=True, slots=True)
class DirectoryIdentity:
    final_path: str
    volume_guid: str
    volume_serial: int
    file_id: bytes

    def mutex_name(self) -> str:
        """Return a bounded, non-secret name stable for this directory identity."""
        material = (
            b"fairtriage-coordinator-directory-v2\0"
            + self.volume_guid.lower().encode("ascii")
            + b"\0"
            + self.volume_serial.to_bytes(8, "little", signed=False)
            + b"\0"
            + self.file_id
        )
        return MUTEX_PREFIX + hashlib.sha256(material).hexdigest()


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _TokenUser(ctypes.Structure):
    _fields_ = [("User", _SidAndAttributes)]


class _TrusteeW(ctypes.Structure):
    pass


_TrusteePointer = ctypes.POINTER(_TrusteeW)
_TrusteeW._fields_ = [
    ("pMultipleTrustee", _TrusteePointer),
    ("MultipleTrusteeOperation", wintypes.DWORD),
    ("TrusteeForm", wintypes.DWORD),
    ("TrusteeType", wintypes.DWORD),
    ("ptstrName", wintypes.LPWSTR),
]


class _ExplicitAccessW(ctypes.Structure):
    _fields_ = [
        ("grfAccessPermissions", wintypes.DWORD),
        ("grfAccessMode", wintypes.DWORD),
        ("grfInheritance", wintypes.DWORD),
        ("Trustee", _TrusteeW),
    ]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class _SecurityDescriptor(ctypes.Structure):
    _fields_ = [
        ("Revision", wintypes.BYTE),
        ("Sbz1", wintypes.BYTE),
        ("Control", wintypes.WORD),
        ("Owner", ctypes.c_void_p),
        ("Group", ctypes.c_void_p),
        ("Sacl", ctypes.c_void_p),
        ("Dacl", ctypes.c_void_p),
    ]


class _FileId128(ctypes.Structure):
    _fields_ = [("Identifier", wintypes.BYTE * 16)]


class _FileIdInfo(ctypes.Structure):
    _fields_ = [
        ("VolumeSerialNumber", ctypes.c_ulonglong),
        ("FileId", _FileId128),
    ]


class _FileAttributeTagInfo(ctypes.Structure):
    _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]


class _AclSizeInformation(ctypes.Structure):
    _fields_ = [
        ("AceCount", wintypes.DWORD),
        ("AclBytesInUse", wintypes.DWORD),
        ("AclBytesFree", wintypes.DWORD),
    ]


class _AceHeader(ctypes.Structure):
    _fields_ = [
        ("AceType", wintypes.BYTE),
        ("AceFlags", wintypes.BYTE),
        ("AceSize", wintypes.WORD),
    ]


class _AccessAllowedAce(ctypes.Structure):
    _fields_ = [
        ("Header", _AceHeader),
        ("Mask", wintypes.DWORD),
        ("SidStart", wintypes.DWORD),
    ]


class _WindowsApi:
    """Lazily loaded Win32 entry points with explicit ABI declarations."""

    def __init__(self) -> None:
        if os.name != "nt" or not hasattr(ctypes, "WinDLL"):
            raise WindowsMutexError("Windows-only coordinator ownership is unavailable")
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self._declare()

    def _declare(self) -> None:
        k = self.kernel32
        a = self.advapi32
        k.GetCurrentProcess.argtypes = []
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        k.OpenProcessToken.restype = wintypes.BOOL
        k.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k.GetTokenInformation.restype = wintypes.BOOL
        k.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        k.CreateFileW.restype = wintypes.HANDLE
        k.GetFileInformationByHandleEx.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        k.GetFileInformationByHandleEx.restype = wintypes.BOOL
        k.GetFinalPathNameByHandleW.argtypes = [
            wintypes.HANDLE,
            wintypes.LPWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        k.GetFinalPathNameByHandleW.restype = wintypes.DWORD
        k.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        k.GetDriveTypeW.restype = wintypes.UINT
        k.GetVolumeInformationW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPWSTR,
            wintypes.DWORD,
        ]
        k.GetVolumeInformationW.restype = wintypes.BOOL
        k.CreateMutexExW.argtypes = [
            ctypes.POINTER(_SecurityAttributes),
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        k.CreateMutexExW.restype = wintypes.HANDLE
        k.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k.OpenMutexW.restype = wintypes.HANDLE
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.WaitForSingleObject.restype = wintypes.DWORD
        k.ReleaseMutex.argtypes = [wintypes.HANDLE]
        k.ReleaseMutex.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.LocalFree.argtypes = [ctypes.c_void_p]
        k.LocalFree.restype = ctypes.c_void_p
        a.SetEntriesInAclW.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(_ExplicitAccessW),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        a.SetEntriesInAclW.restype = wintypes.DWORD
        a.InitializeSecurityDescriptor.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        a.InitializeSecurityDescriptor.restype = wintypes.BOOL
        a.SetSecurityDescriptorDacl.argtypes = [
            ctypes.c_void_p,
            wintypes.BOOL,
            ctypes.c_void_p,
            wintypes.BOOL,
        ]
        a.SetSecurityDescriptorDacl.restype = wintypes.BOOL
        a.GetSecurityInfo.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        a.GetSecurityInfo.restype = wintypes.DWORD
        a.GetAclInformation.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        a.GetAclInformation.restype = wintypes.BOOL
        a.GetAce.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        a.GetAce.restype = wintypes.BOOL
        a.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        a.EqualSid.restype = wintypes.BOOL
        a.IsValidSid.argtypes = [ctypes.c_void_p]
        a.IsValidSid.restype = wintypes.BOOL
        a.GetLengthSid.argtypes = [ctypes.c_void_p]
        a.GetLengthSid.restype = wintypes.DWORD

    @staticmethod
    def last_error(operation: str) -> WindowsMutexError:
        return WindowsMutexError(operation, ctypes.get_last_error())


class WindowsNamedMutexAdapter:
    """Thread-affine owner adapter; a waiter uses a separate SYNCHRONIZE-only handle."""

    TOKEN_QUERY = 0x0008
    TOKEN_USER_CLASS = 1
    FILE_READ_ATTRIBUTES = 0x0080
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    FILE_ATTRIBUTE_DIRECTORY = 0x00000010
    FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
    FILE_ID_INFO_CLASS = 18
    FILE_NAME_NORMALIZED = 0x0
    VOLUME_NAME_GUID = 0x1
    DRIVE_FIXED = 3
    SECURITY_DESCRIPTOR_REVISION = 1
    SET_ACCESS = 2
    NO_INHERITANCE = 0
    TRUSTEE_IS_SID = 0
    TRUSTEE_IS_USER = 1
    SE_KERNEL_OBJECT = 6
    OWNER_SECURITY_INFORMATION = 0x00000001
    DACL_SECURITY_INFORMATION = 0x00000004
    ACL_SIZE_INFORMATION_CLASS = 2
    ACCESS_ALLOWED_ACE_TYPE = 0

    def __init__(self, state_dir: Path) -> None:
        self._state_dir = Path(state_dir)
        self._api: _WindowsApi | None = None
        self._owner_thread_id: int | None = None
        self._directory_handle: int | None = None
        self._mutex_handle: int | None = None
        self._identity: DirectoryIdentity | None = None
        self._owns_mutex = False
        self._wait_attempted = False
        self._release_attempted = False
        self._close_attempted = False

    @property
    def owns_mutex(self) -> bool:
        return self._owns_mutex

    @property
    def identity(self) -> DirectoryIdentity | None:
        return self._identity

    def bind_to_current_thread(self) -> None:
        if self._owner_thread_id is not None:
            raise WindowsMutexError("adapter already bound to a thread")
        self._owner_thread_id = threading.get_ident()
        if os.name != "nt":
            raise WindowsMutexError(
                "Windows named mutex ownership is unavailable on this platform"
            )
        self._api = _WindowsApi()

    def acquire(self, timeout_ms: int) -> MutexWaitOutcome:
        self._assert_owner_thread()
        if self._wait_attempted:
            raise WindowsMutexError("mutex acquisition wait already attempted")
        if timeout_ms != 10000:
            raise WindowsMutexError(
                "coordinator wait must use the approved 10000 ms timeout"
            )
        self._wait_attempted = True
        self._open_and_identify_directory()
        assert self._identity is not None
        name = self._identity.mutex_name()
        _sid_buffer, sid = self._current_user_sid()
        acl = ctypes.c_void_p()
        mutex_handle: int | None = None
        try:
            security_descriptor = ctypes.create_string_buffer(
                ctypes.sizeof(_SecurityDescriptor)
            )
            sa = self._build_security_attributes(sid, acl, security_descriptor)
            assert self._api is not None
            ctypes.set_last_error(0)
            mutex_handle = self._api.kernel32.CreateMutexExW(
                ctypes.byref(sa), name, 0, OWNER_ACCESS
            )
            create_error = ctypes.get_last_error()
            if not mutex_handle:
                raise WindowsMutexError("CreateMutexExW", create_error)
            if create_error == ERROR_ALREADY_EXISTS:
                self._validate_existing_mutex_security(name, sid)
            self._mutex_handle = int(mutex_handle)
        except BaseException:
            if mutex_handle:
                self._close_raw_handle(
                    int(mutex_handle), "close mutex after acquisition setup failure"
                )
            raise
        finally:
            if acl.value:
                assert self._api is not None
                freed = self._api.kernel32.LocalFree(acl)
                if freed:
                    raise self._api.last_error("LocalFree ACL")

        assert self._mutex_handle is not None and self._api is not None
        ctypes.set_last_error(0)
        result = int(
            self._api.kernel32.WaitForSingleObject(self._mutex_handle, timeout_ms)
        )
        if result == WAIT_OBJECT_0:
            self._owns_mutex = True
            self.revalidate_identity()
            return MutexWaitOutcome.CLEAN
        if result == WAIT_ABANDONED:
            self._owns_mutex = True
            self.revalidate_identity()
            return MutexWaitOutcome.ABANDONED
        if result == WAIT_TIMEOUT:
            return MutexWaitOutcome.TIMEOUT
        if result == WAIT_FAILED:
            raise self._api.last_error("WaitForSingleObject")
        raise WindowsMutexError(f"unexpected WaitForSingleObject result 0x{result:08x}")

    def revalidate_identity(self) -> DirectoryIdentity:
        """Reopen the configured path and fail if it no longer names this directory."""
        self._assert_owner_thread()
        if self._identity is None or self._directory_handle is None:
            raise WindowsMutexError("directory identity is not initialized")
        handle = self._open_directory_handle()
        try:
            current = self._read_directory_identity(handle)
        finally:
            self._close_raw_handle(handle, "close directory revalidation handle")
        if (
            current.volume_guid.lower() != self._identity.volume_guid.lower()
            or current.volume_serial != self._identity.volume_serial
            or current.file_id != self._identity.file_id
        ):
            raise WindowsMutexError("application state directory identity changed")
        return current

    def release(self) -> None:
        self._assert_owner_thread()
        if not self._owns_mutex or self._mutex_handle is None:
            raise WindowsMutexError("ReleaseMutex requested without acquired ownership")
        if self._release_attempted:
            raise WindowsMutexError("ReleaseMutex already attempted")
        self._release_attempted = True
        assert self._api is not None
        ctypes.set_last_error(0)
        if not self._api.kernel32.ReleaseMutex(self._mutex_handle):
            raise self._api.last_error("ReleaseMutex")
        self._owns_mutex = False

    def close(self) -> None:
        self._assert_owner_thread()
        if self._close_attempted:
            return
        self._close_attempted = True
        errors: list[WindowsMutexError] = []
        if self._mutex_handle is not None:
            handle = self._mutex_handle
            self._mutex_handle = None
            try:
                self._close_raw_handle(handle, "CloseHandle mutex")
            except WindowsMutexError as error:
                errors.append(error)
        if self._directory_handle is not None:
            handle = self._directory_handle
            self._directory_handle = None
            try:
                self._close_raw_handle(
                    handle, "CloseHandle application state directory"
                )
            except WindowsMutexError as error:
                errors.append(error)
        if errors:
            raise WindowsMutexError("; ".join(str(error) for error in errors))

    def _open_and_identify_directory(self) -> None:
        path = self._state_dir
        raw = os.fspath(path)
        if not path.is_absolute():
            raise WindowsMutexError("application state directory is not absolute")
        drive, tail = ntpath.splitdrive(raw)
        if (
            raw.startswith(("\\\\", "//"))
            or len(drive) != 2
            or drive[1] != ":"
            or not tail.startswith(("\\", "/"))
        ):
            raise WindowsMutexError(
                "application state directory must be a local drive path"
            )
        if not path.is_dir():
            raise WindowsMutexError("application state directory does not exist")
        handle = self._open_directory_handle()
        try:
            identity = self._read_directory_identity(handle)
        except BaseException:
            self._close_raw_handle(handle, "close directory after identity failure")
            raise
        self._directory_handle = handle
        self._identity = identity

    def _open_directory_handle(self) -> int:
        assert self._api is not None
        ctypes.set_last_error(0)
        handle = self._api.kernel32.CreateFileW(
            os.fspath(self._state_dir),
            self.FILE_READ_ATTRIBUTES,
            self.FILE_SHARE_READ | self.FILE_SHARE_WRITE,
            None,
            self.OPEN_EXISTING,
            self.FILE_FLAG_BACKUP_SEMANTICS,
            None,
        )
        if not handle or int(handle) == INVALID_HANDLE_VALUE:
            raise self._api.last_error("CreateFileW directory")
        return int(handle)

    def _read_directory_identity(self, handle: int) -> DirectoryIdentity:
        assert self._api is not None
        attributes = _FileAttributeTagInfo()
        ctypes.set_last_error(0)
        if not self._api.kernel32.GetFileInformationByHandleEx(
            handle,
            self.FILE_ATTRIBUTE_TAG_INFO_CLASS,
            ctypes.byref(attributes),
            ctypes.sizeof(attributes),
        ):
            raise self._api.last_error(
                "GetFileInformationByHandleEx(FileAttributeTagInfo)"
            )
        if not attributes.FileAttributes & self.FILE_ATTRIBUTE_DIRECTORY:
            raise WindowsMutexError("application state path is not a directory")

        final_path = self._final_path(handle)
        volume_match = re.match(r"^\\\\\?\\Volume\{([0-9A-Fa-f-]{36})\}\\", final_path)
        if volume_match is None:
            raise WindowsMutexError(
                "final directory path is not a local volume-GUID path"
            )
        volume_guid = volume_match.group(1).lower()
        volume_root = final_path[: volume_match.end()]
        drive_type = int(self._api.kernel32.GetDriveTypeW(volume_root))
        if drive_type != self.DRIVE_FIXED:
            raise WindowsMutexError(
                "application state volume is not a supported fixed local volume"
            )
        filesystem = ctypes.create_unicode_buffer(32)
        ctypes.set_last_error(0)
        if not self._api.kernel32.GetVolumeInformationW(
            volume_root, None, 0, None, None, None, filesystem, len(filesystem)
        ):
            raise self._api.last_error("GetVolumeInformationW")
        if filesystem.value.upper() not in {"NTFS", "REFS"}:
            raise WindowsMutexError("application state filesystem is unsupported")

        file_info = _FileIdInfo()
        ctypes.set_last_error(0)
        if not self._api.kernel32.GetFileInformationByHandleEx(
            handle,
            self.FILE_ID_INFO_CLASS,
            ctypes.byref(file_info),
            ctypes.sizeof(file_info),
        ):
            raise self._api.last_error("GetFileInformationByHandleEx(FileIdInfo)")
        file_id = bytes(file_info.FileId.Identifier)
        if len(file_id) != 16 or not any(file_id):
            raise WindowsMutexError("application state directory file ID is invalid")
        return DirectoryIdentity(
            final_path=final_path,
            volume_guid=volume_guid,
            volume_serial=int(file_info.VolumeSerialNumber),
            file_id=file_id,
        )

    def _final_path(self, handle: int) -> str:
        assert self._api is not None
        size = 512
        while size <= 32768:
            buffer = ctypes.create_unicode_buffer(size)
            ctypes.set_last_error(0)
            length = int(
                self._api.kernel32.GetFinalPathNameByHandleW(
                    handle,
                    buffer,
                    size,
                    self.FILE_NAME_NORMALIZED | self.VOLUME_NAME_GUID,
                )
            )
            if length == 0:
                raise self._api.last_error("GetFinalPathNameByHandleW")
            if length < size:
                return buffer.value
            size = length + 1
        raise WindowsMutexError("final application state path exceeds supported length")

    def _current_user_sid(self) -> tuple[ctypes.Array[ctypes.c_char], int]:
        assert self._api is not None
        token = wintypes.HANDLE()
        ctypes.set_last_error(0)
        if not self._api.kernel32.OpenProcessToken(
            self._api.kernel32.GetCurrentProcess(),
            self.TOKEN_QUERY,
            ctypes.byref(token),
        ):
            raise self._api.last_error("OpenProcessToken")
        token_buffer: ctypes.Array[ctypes.c_char] | None = None
        error: BaseException | None = None
        sid_value = 0
        try:
            needed = wintypes.DWORD()
            ctypes.set_last_error(0)
            size_probe = self._api.kernel32.GetTokenInformation(
                token, self.TOKEN_USER_CLASS, None, 0, ctypes.byref(needed)
            )
            size_error = ctypes.get_last_error()
            if (
                size_probe
                or size_error != ERROR_INSUFFICIENT_BUFFER
                or not needed.value
            ):
                raise WindowsMutexError("GetTokenInformation size", size_error)
            token_buffer = ctypes.create_string_buffer(needed.value)
            ctypes.set_last_error(0)
            if not self._api.kernel32.GetTokenInformation(
                token,
                self.TOKEN_USER_CLASS,
                ctypes.cast(token_buffer, ctypes.c_void_p),
                needed,
                ctypes.byref(needed),
            ):
                raise self._api.last_error("GetTokenInformation(TokenUser)")
            token_user = ctypes.cast(token_buffer, ctypes.POINTER(_TokenUser)).contents
            sid_value = int(token_user.User.Sid or 0)
            if not sid_value or not self._api.advapi32.IsValidSid(sid_value):
                raise WindowsMutexError("current account SID is invalid")
        except BaseException as caught:
            error = caught
        ctypes.set_last_error(0)
        close_error = None
        if not self._api.kernel32.CloseHandle(token):
            close_error = self._api.last_error("CloseHandle process token")
        if error is not None:
            if close_error is not None:
                raise WindowsMutexError(f"{error}; {close_error}") from error
            raise error
        if close_error is not None:
            raise close_error
        assert token_buffer is not None and sid_value
        return token_buffer, sid_value

    def _build_security_attributes(
        self,
        sid: int,
        acl: ctypes.c_void_p,
        security_descriptor: ctypes.Array[ctypes.c_char],
    ) -> _SecurityAttributes:
        assert self._api is not None
        entry = _ExplicitAccessW()
        entry.grfAccessPermissions = ACCOUNT_DACL_ACCESS
        entry.grfAccessMode = self.SET_ACCESS
        entry.grfInheritance = self.NO_INHERITANCE
        entry.Trustee.pMultipleTrustee = None
        entry.Trustee.MultipleTrusteeOperation = 0
        entry.Trustee.TrusteeForm = self.TRUSTEE_IS_SID
        entry.Trustee.TrusteeType = self.TRUSTEE_IS_USER
        entry.Trustee.ptstrName = ctypes.cast(ctypes.c_void_p(sid), wintypes.LPWSTR)
        error = int(
            self._api.advapi32.SetEntriesInAclW(
                1, ctypes.byref(entry), None, ctypes.byref(acl)
            )
        )
        if error != 0:
            raise WindowsMutexError("SetEntriesInAclW", error)
        descriptor_pointer = ctypes.cast(security_descriptor, ctypes.c_void_p)
        if not self._api.advapi32.InitializeSecurityDescriptor(
            descriptor_pointer, self.SECURITY_DESCRIPTOR_REVISION
        ):
            raise self._api.last_error("InitializeSecurityDescriptor")
        if not self._api.advapi32.SetSecurityDescriptorDacl(
            descriptor_pointer, True, acl, False
        ):
            raise self._api.last_error("SetSecurityDescriptorDacl")
        return _SecurityAttributes(
            ctypes.sizeof(_SecurityAttributes),
            ctypes.cast(security_descriptor, ctypes.c_void_p),
            False,
        )

    def _validate_existing_mutex_security(self, name: str, sid: int) -> None:
        assert self._api is not None
        ctypes.set_last_error(0)
        query_handle = self._api.kernel32.OpenMutexW(READ_CONTROL, False, name)
        if not query_handle:
            raise self._api.last_error("OpenMutexW(READ_CONTROL) for existing DACL")
        query_handle = int(query_handle)
        owner = ctypes.c_void_p()
        dacl = ctypes.c_void_p()
        descriptor = ctypes.c_void_p()
        failure: BaseException | None = None
        try:
            error = int(
                self._api.advapi32.GetSecurityInfo(
                    query_handle,
                    self.SE_KERNEL_OBJECT,
                    self.OWNER_SECURITY_INFORMATION | self.DACL_SECURITY_INFORMATION,
                    ctypes.byref(owner),
                    None,
                    ctypes.byref(dacl),
                    None,
                    ctypes.byref(descriptor),
                )
            )
            if error != 0:
                raise WindowsMutexError("GetSecurityInfo existing mutex", error)
            if not owner.value or not self._api.advapi32.EqualSid(owner, sid):
                raise WindowsMutexError(
                    "existing mutex owner SID is not the current account"
                )
            if not dacl.value:
                raise WindowsMutexError("existing mutex has a null or missing DACL")
            acl_info = _AclSizeInformation()
            if not self._api.advapi32.GetAclInformation(
                dacl,
                ctypes.byref(acl_info),
                ctypes.sizeof(acl_info),
                self.ACL_SIZE_INFORMATION_CLASS,
            ):
                raise self._api.last_error("GetAclInformation existing mutex")
            if acl_info.AceCount != 1:
                raise WindowsMutexError("existing mutex DACL is not account-restricted")
            ace_pointer = ctypes.c_void_p()
            if not self._api.advapi32.GetAce(dacl, 0, ctypes.byref(ace_pointer)):
                raise self._api.last_error("GetAce existing mutex")
            if not ace_pointer.value:
                raise WindowsMutexError("existing mutex DACL ACE pointer is null")
            header = ctypes.cast(ace_pointer, ctypes.POINTER(_AceHeader)).contents
            if header.AceType != self.ACCESS_ALLOWED_ACE_TYPE or header.AceFlags != 0:
                raise WindowsMutexError(
                    "existing mutex DACL contains an unsupported ACE"
                )
            sid_offset = _AccessAllowedAce.SidStart.offset
            if header.AceSize < sid_offset + 8:
                raise WindowsMutexError("existing mutex DACL ACE is truncated")
            ace = ctypes.cast(ace_pointer, ctypes.POINTER(_AccessAllowedAce)).contents
            existing_sid = ace_pointer.value + sid_offset
            if not self._api.advapi32.IsValidSid(existing_sid):
                raise WindowsMutexError("existing mutex DACL SID is invalid")
            sid_length = int(self._api.advapi32.GetLengthSid(existing_sid))
            if (
                not sid_length
                or header.AceSize != sid_offset + sid_length
                or int(ace.Mask) != ACCOUNT_DACL_ACCESS
                or not self._api.advapi32.EqualSid(existing_sid, sid)
            ):
                raise WindowsMutexError(
                    "existing mutex DACL does not match the account policy"
                )
        except BaseException as error:
            failure = error

        cleanup_errors: list[str] = []
        if descriptor.value:
            freed = self._api.kernel32.LocalFree(descriptor)
            if freed:
                cleanup_errors.append("LocalFree existing security descriptor failed")
        ctypes.set_last_error(0)
        if not self._api.kernel32.CloseHandle(query_handle):
            cleanup_errors.append(
                f"CloseHandle DACL query handle failed (winerror={ctypes.get_last_error()})"
            )
        if failure is not None:
            if cleanup_errors:
                raise WindowsMutexError(
                    f"{failure}; {'; '.join(cleanup_errors)}"
                ) from failure
            raise failure
        if cleanup_errors:
            raise WindowsMutexError("; ".join(cleanup_errors))

    def _close_raw_handle(self, handle: int, operation: str) -> None:
        assert self._api is not None
        ctypes.set_last_error(0)
        if not self._api.kernel32.CloseHandle(handle):
            raise self._api.last_error(operation)

    def _assert_owner_thread(self) -> None:
        if (
            self._owner_thread_id is None
            or threading.get_ident() != self._owner_thread_id
        ):
            raise WindowsMutexError(
                "Windows mutex adapter used outside its coordinator thread"
            )
