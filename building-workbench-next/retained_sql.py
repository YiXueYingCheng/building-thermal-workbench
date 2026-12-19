"""Opt-in filesystem compression of a newly verified local trial only.

SQLite still reads the original bytes. Never use physical savings to relax
calibration limits, disk admission, or the logical sizes in the signed sample.
"""
import ctypes
import hashlib
import os
import stat


def _compress_file(path, expected):
    import msvcrt
    from ctypes import wintypes as wt

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
    create.restype = wt.HANDLE
    # Existing file only, no share, open reparse points themselves. Do not
    # follow a replacement link or compress another result through a hard link.
    handle = create(str(path), 0xc0000000, 0, None, 3, 0x00200000, None)
    if handle == wt.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(wt.HANDLE(handle))
        raise
    with os.fdopen(fd, 'r+b') as stream:
        info = os.fstat(fd)
        if (info.st_nlink != 1 or not stat.S_ISREG(info.st_mode)
                or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise OSError('需要独占的普通文件。')
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError('试跑库与原记录不符，未压缩。')
        # FSCTL_SET_COMPRESSION with COMPRESSION_FORMAT_DEFAULT, using the
        # same exclusively opened handle as the pre/post content checks.
        fmt, done = wt.WORD(1), wt.DWORD()
        ok = kernel.DeviceIoControl(wt.HANDLE(handle), 0x9c040, ctypes.byref(fmt), ctypes.sizeof(fmt),
                                    None, 0, ctypes.byref(done), None)
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        stream.seek(0)
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError('压缩后原始 SQL 校验未通过，停止登记。')


def _bytes(path):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    size = kernel.GetCompressedFileSizeW
    size.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
    size.restype = ctypes.c_ulong
    high = ctypes.c_ulong()
    ctypes.set_last_error(0)
    low = size(str(path), ctypes.byref(high))
    if low == 0xffffffff and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    return (high.value << 32) + low


def compress_trial(folder, expected):
    """Return a receipt for this attempt. Normal artifact verification follows."""
    path = folder/'run/eplusout.sql'
    if os.name != 'nt':
        return dict(status='unsupported')
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve() != path
                or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return dict(status='skipped')
        before = _bytes(path)
        was_compressed = info.st_file_attributes & stat.FILE_ATTRIBUTE_COMPRESSED
        if not was_compressed:
            _compress_file(path, expected)
        if not path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_COMPRESSED:
            return dict(status='unavailable')
        return dict(status='already' if was_compressed else 'compressed', logical_bytes=info.st_size,
                    before_bytes=before, allocated_bytes=_bytes(path))
    except OSError:
        # A volume may not implement compression or another reader may have
        # the file open. This option never changes the validity of the data.
        return dict(status='unavailable')
