"""Descriptor-bound safe file I/O and LC_ALL=C subprocess helpers."""

import os
import pwd
import re
import secrets
import stat
import subprocess
from pathlib import Path

_COMPONENT_RE = re.compile(r"[A-Za-z0-9._-]+")
DEFAULT_MAX_READ_BYTES = 262144
DEFAULT_MAX_WRITE_BYTES = 4 * 1024 * 1024


def _ok_component(name: str) -> bool:
    return bool(_COMPONENT_RE.fullmatch(name)) and name not in (".", "..")


def trusted_home() -> Path:
    """Return the user's home directory from passwd (ignoring attacker-controlled $HOME)."""
    return Path(pwd.getpwuid(os.geteuid()).pw_dir)


def open_dir_chain(
    rel_parts: list[str],
    leaf_mode: int | None = 0o700,
    *,
    create: bool = True,
) -> int:
    """Walk from passwd home with held O_NOFOLLOW descriptors; return final dirfd."""
    if not rel_parts or not all(_ok_component(p) for p in rel_parts):
        raise PermissionError("Refusing invalid directory chain")
    home = trusted_home()
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    uid = os.geteuid()
    try:
        for idx, name in enumerate(rel_parts):
            is_leaf = idx == len(rel_parts) - 1
            dir_mode = 0o700 if (is_leaf and leaf_mode is not None) else 0o755
            try:
                nfd = os.open(
                    name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=fd,
                )
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(name, dir_mode, dir_fd=fd)
                except FileExistsError:
                    pass
                nfd = os.open(
                    name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=fd,
                )
            os.close(fd)
            fd = nfd
            st = os.fstat(fd)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid:
                raise PermissionError(f"Untrusted directory component: {name}")
            if is_leaf and leaf_mode is not None and (st.st_mode & 0o077):
                os.fchmod(fd, leaf_mode)
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_parent_dirfd(path: Path, *, create: bool = True) -> tuple[int, str]:
    """Open the parent directory of `path` safely without following symlinks on owned components."""
    filename = path.name
    if not _ok_component(filename):
        raise PermissionError(f"Refusing unsafe filename: {filename}")
    home_parts = trusted_home().parts
    parent_parts = path.parent.parts
    if len(parent_parts) > len(home_parts) and parent_parts[: len(home_parts)] == home_parts:
        rel_parts = list(parent_parts[len(home_parts) :])
        leaf_mode = 0o700 if "simonez-btquality" in rel_parts else None
        return open_dir_chain(rel_parts, leaf_mode=leaf_mode, create=create), filename

    # Fallback for non-home paths (e.g. isolated TemporaryDirectory in unit tests)
    abs_parent = Path(os.path.abspath(str(path.parent)))
    if not abs_parent.is_absolute():
        raise PermissionError(f"Refusing relative path: {path}")
    anchor = abs_parent.anchor or "/"
    fd = os.open(anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    uid = os.geteuid()
    try:
        for name in abs_parent.parts[1:]:
            if not _ok_component(name):
                raise PermissionError(f"Refusing invalid directory component: {name}")
            try:
                nfd = os.open(
                    name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=fd,
                )
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                nfd = os.open(
                    name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    dir_fd=fd,
                )
            os.close(fd)
            fd = nfd
            st = os.fstat(fd)
            if not stat.S_ISDIR(st.st_mode) or (st.st_uid != uid and st.st_uid != 0):
                raise PermissionError(f"Untrusted directory component: {name}")
        return fd, filename
    except BaseException:
        os.close(fd)
        raise


def read_bounded_bytes(path: Path, max_bytes: int = DEFAULT_MAX_READ_BYTES) -> bytes | None:
    """Read a regular non-symlink file via held dirfd + O_NOFOLLOW|O_NONBLOCK up to `max_bytes`."""
    try:
        dirfd, filename = open_parent_dirfd(path, create=False)
    except FileNotFoundError:
        return None
    try:
        try:
            fd = os.open(
                filename,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=dirfd,
            )
        except FileNotFoundError:
            return None
        try:
            st = os.fstat(fd)
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_uid != os.geteuid()
                or st.st_nlink != 1
                or st.st_size > max_bytes
            ):
                raise PermissionError(f"Refusing unsafe or oversized file: {path}")
            os.set_blocking(fd, True)
            chunks: list[bytes] = []
            total = 0
            while total <= max_bytes:
                chunk = os.read(fd, min(65536, max_bytes + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            if total > max_bytes:
                raise PermissionError(f"File exceeded byte limit ({max_bytes}): {path}")
            return b"".join(chunks)
        finally:
            os.close(fd)
    finally:
        os.close(dirfd)


def read_bounded_text(path: Path, max_bytes: int = DEFAULT_MAX_READ_BYTES) -> str | None:
    """Read a UTF-8 text file safely up to `max_bytes`; raise OSError on invalid UTF-8."""
    raw = read_bounded_bytes(path, max_bytes=max_bytes)
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OSError(f"Invalid UTF-8 in {path}: {exc}") from exc


def atomic_write_bytes(
    path: Path,
    data: bytes,
    mode: int = 0o600,
    max_bytes: int = DEFAULT_MAX_WRITE_BYTES,
) -> None:
    """Atomically write `data` to `path` via exclusive temp file in held dirfd with fsync."""
    if len(data) > max_bytes:
        raise ValueError(f"Payload too large ({len(data)} > {max_bytes})")
    dirfd, filename = open_parent_dirfd(path, create=True)
    try:
        try:
            lst = os.lstat(filename, dir_fd=dirfd)
            if stat.S_ISLNK(lst.st_mode):
                raise OSError(f"Refusing to overwrite symlink: {path}")
        except FileNotFoundError:
            pass
        tmp = f".{filename}.{secrets.token_hex(8)}.tmp"
        fd = os.open(
            tmp,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            mode,
            dir_fd=dirfd,
        )
        try:
            os.fchmod(fd, mode)
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError(f"Short write on {path}")
                view = view[written:]
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            try:
                os.unlink(tmp, dir_fd=dirfd)
            except OSError:
                pass
            raise
        os.close(fd)
        try:
            os.replace(tmp, filename, src_dir_fd=dirfd, dst_dir_fd=dirfd)
            os.fsync(dirfd)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=dirfd)
            except OSError:
                pass
            raise
    finally:
        os.close(dirfd)


def atomic_write_text(
    path: Path,
    content: str,
    mode: int = 0o600,
    max_bytes: int = DEFAULT_MAX_WRITE_BYTES,
) -> None:
    """Atomically write UTF-8 text to `path`."""
    atomic_write_bytes(path, content.encode("utf-8"), mode=mode, max_bytes=max_bytes)


def unlink_non_symlink(path: Path) -> None:
    """Unlink `path` safely inside held dirfd, refusing symlink targets."""
    try:
        dirfd, filename = open_parent_dirfd(path, create=False)
    except FileNotFoundError:
        return
    try:
        try:
            lst = os.lstat(filename, dir_fd=dirfd)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(lst.st_mode):
            raise OSError(f"Refusing to unlink symlink: {path}")
        os.unlink(filename, dir_fd=dirfd)
    finally:
        os.close(dirfd)


def c_locale_env() -> dict[str, str]:
    """Return environment with LC_ALL=C and LANG=C for deterministic CLI parsing."""
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


def run_c_cmd(
    cmd: list[str],
    *,
    timeout: float = 3.0,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run subprocess with LC_ALL=C, captured text, and explicit timeout."""
    try:
        return subprocess.run(
            cmd,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=c_locale_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError(str(exc)) from exc
