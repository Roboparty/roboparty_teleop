"""Zero-pickle binary framing and latest-frame IPC over file descriptors."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import errno
import json
import math
import os
import select
import struct
import threading
import time
from typing import Any, Mapping

import numpy as np

MAGIC = b"RPT1"
HEADER_STRUCT = struct.Struct("!4sBBHIQ")
TIMESTAMP_STRUCT = struct.Struct("!Q")
FRAME_LEN_STRUCT = struct.Struct("!I")
ARRAY_NAME_LEN_STRUCT = struct.Struct("!H")
ARRAY_META_STRUCT = struct.Struct("!BB")
DIM_STRUCT = struct.Struct("!I")

FIXED_HEADER_SIZE = HEADER_STRUCT.size + TIMESTAMP_STRUCT.size  # 20 + 8 = 28 bytes
DEFAULT_MAX_PAYLOAD_BYTES = 4 * 1024 * 1024  # 4 MiB

MSG_READY = 1
MSG_FRAME = 2
MSG_RESULT = 3
MSG_ERROR = 4
MSG_SHUTDOWN = 5
MSG_PING = 6

VALID_MSG_TYPES = frozenset(
    {MSG_READY, MSG_FRAME, MSG_RESULT, MSG_ERROR, MSG_SHUTDOWN, MSG_PING}
)
COALESCABLE_MSG_TYPES = frozenset({MSG_FRAME, MSG_RESULT})

FLAG_NONE = 0
FLAG_RESET = 1

_DTYPE_TABLE: tuple[tuple[int, np.dtype[Any]], ...] = (
    (1, np.dtype("float32")),
    (2, np.dtype("float64")),
    (3, np.dtype("float16")),
    (4, np.dtype("int8")),
    (5, np.dtype("int16")),
    (6, np.dtype("int32")),
    (7, np.dtype("int64")),
    (8, np.dtype("uint8")),
    (9, np.dtype("uint16")),
    (10, np.dtype("uint32")),
    (11, np.dtype("uint64")),
    (12, np.dtype("bool")),
)
_CODE_TO_DTYPE: dict[int, np.dtype[Any]] = {code: dt for code, dt in _DTYPE_TABLE}
_DTYPE_NAME_TO_CODE: dict[str, tuple[int, np.dtype[Any]]] = {
    dt.name: (code, dt) for code, dt in _DTYPE_TABLE
}


class BinaryIPCError(RuntimeError):
    """Base error for binary IPC operations."""


class BinaryIPCClosedError(BinaryIPCError):
    """Raised when the IPC peer closes the stream or pipe."""


class BinaryIPCProtocolError(BinaryIPCError):
    """Raised when a frame violates binary framing or payload bounds."""


@dataclass(frozen=True, slots=True)
class BinaryMessage:
    """Decoded binary IPC message."""

    msg_type: int
    seq: int
    timestamp_ns: int
    arrays: dict[str, np.ndarray]
    meta: dict[str, Any]
    flags: int = FLAG_NONE


class BinaryFrameCodec:
    """Encode and decode zero-pickle binary frames with compact JSON metadata."""

    def __init__(self, *, max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES) -> None:
        if max_payload_bytes < FIXED_HEADER_SIZE:
            raise ValueError("max_payload_bytes must be at least header size")
        self.max_payload_bytes = int(max_payload_bytes)

    def encode_frame(
        self,
        msg_type: int,
        seq: int,
        timestamp_ns: int,
        arrays: Mapping[str, np.ndarray] | None = None,
        meta: Mapping[str, Any] | None = None,
        flags: int = FLAG_NONE,
    ) -> bytes:
        """Serialize one message into a self-contained binary frame."""
        if msg_type not in VALID_MSG_TYPES:
            raise BinaryIPCProtocolError(f"unsupported msg_type: {msg_type}")
        if not 0 <= flags <= 0xFF:
            raise BinaryIPCProtocolError(f"flags out of uint8 range: {flags}")
        if seq < 0 or timestamp_ns < 0:
            raise BinaryIPCProtocolError("seq and timestamp_ns must be non-negative")

        if meta:
            meta_bytes = json.dumps(
                dict(meta), separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
        else:
            meta_bytes = b""
        if len(meta_bytes) > 0xFFFF:
            raise BinaryIPCProtocolError(
                f"encoded metadata exceeds 65535 bytes ({len(meta_bytes)})"
            )

        array_items = list((arrays or {}).items())
        parts: list[bytes | memoryview] = [
            HEADER_STRUCT.pack(
                MAGIC,
                int(msg_type),
                int(flags),
                len(meta_bytes),
                len(array_items),
                int(seq),
            ),
            TIMESTAMP_STRUCT.pack(int(timestamp_ns)),
        ]
        total_bytes = FIXED_HEADER_SIZE
        if meta_bytes:
            parts.append(meta_bytes)
            total_bytes += len(meta_bytes)

        for name, raw_array in array_items:
            name_bytes = str(name).encode("utf-8")
            if len(name_bytes) > 0xFFFF:
                raise BinaryIPCProtocolError(f"array name too long: {name!r}")
            arr = np.asarray(raw_array)
            dtype_entry = _DTYPE_NAME_TO_CODE.get(arr.dtype.name)
            if dtype_entry is None:
                raise BinaryIPCProtocolError(
                    f"unsupported numpy dtype for array {name!r}: {arr.dtype}"
                )
            dtype_code, canonical_dtype = dtype_entry
            if arr.ndim > 0xFF:
                raise BinaryIPCProtocolError(
                    f"array {name!r} ndim exceeds 255 ({arr.ndim})"
                )
            if arr.ndim == 0:
                contig = arr.astype(canonical_dtype, copy=False)
            else:
                contig = np.ascontiguousarray(arr, dtype=canonical_dtype)
            shape_bytes = (
                struct.pack(f"!{contig.ndim}I", *contig.shape)
                if contig.ndim > 0
                else b""
            )
            if contig.nbytes == 0:
                raw_view: bytes | memoryview = b""
            elif contig.ndim == 0:
                raw_view = contig.tobytes()
            else:
                raw_view = memoryview(contig).cast("B")
            parts.append(ARRAY_NAME_LEN_STRUCT.pack(len(name_bytes)))
            parts.append(name_bytes)
            parts.append(ARRAY_META_STRUCT.pack(dtype_code, contig.ndim))
            if shape_bytes:
                parts.append(shape_bytes)
            parts.append(raw_view)
            total_bytes += (
                ARRAY_NAME_LEN_STRUCT.size
                + len(name_bytes)
                + ARRAY_META_STRUCT.size
                + len(shape_bytes)
                + len(raw_view)
            )
            if total_bytes > self.max_payload_bytes:
                raise BinaryIPCProtocolError(
                    f"frame size {total_bytes} exceeds max_payload_bytes {self.max_payload_bytes}"
                )

        if total_bytes > self.max_payload_bytes:
            raise BinaryIPCProtocolError(
                f"frame size {total_bytes} exceeds max_payload_bytes {self.max_payload_bytes}"
            )
        return b"".join(parts)

    def decode_frame(self, data: bytes | bytearray | memoryview) -> BinaryMessage:
        """Deserialize a binary frame produced by :meth:`encode_frame`."""
        view = memoryview(data)
        total = len(view)
        if total < FIXED_HEADER_SIZE:
            raise BinaryIPCProtocolError(
                f"truncated frame header: {total} < {FIXED_HEADER_SIZE}"
            )
        if total > self.max_payload_bytes:
            raise BinaryIPCProtocolError(
                f"frame size {total} exceeds max_payload_bytes {self.max_payload_bytes}"
            )

        magic, msg_type, flags, meta_len, array_count, seq = HEADER_STRUCT.unpack_from(
            view, 0
        )
        if magic != MAGIC:
            raise BinaryIPCProtocolError(f"invalid binary IPC magic: {magic!r}")
        if msg_type not in VALID_MSG_TYPES:
            raise BinaryIPCProtocolError(f"unsupported msg_type: {msg_type}")
        (timestamp_ns,) = TIMESTAMP_STRUCT.unpack_from(view, HEADER_STRUCT.size)
        offset = FIXED_HEADER_SIZE

        if offset + meta_len > total:
            raise BinaryIPCProtocolError("truncated metadata block")
        if meta_len:
            try:
                parsed = json.loads(bytes(view[offset : offset + meta_len]).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise BinaryIPCProtocolError(f"invalid metadata JSON: {exc}") from exc
            if not isinstance(parsed, dict):
                raise BinaryIPCProtocolError("metadata JSON must decode to a dict")
            meta: dict[str, Any] = parsed
            offset += meta_len
        else:
            meta = {}

        arrays: dict[str, np.ndarray] = {}
        for _ in range(array_count):
            if offset + ARRAY_NAME_LEN_STRUCT.size > total:
                raise BinaryIPCProtocolError("truncated array name length")
            (name_len,) = ARRAY_NAME_LEN_STRUCT.unpack_from(view, offset)
            offset += ARRAY_NAME_LEN_STRUCT.size

            if offset + name_len + ARRAY_META_STRUCT.size > total:
                raise BinaryIPCProtocolError("truncated array descriptor")
            try:
                name = bytes(view[offset : offset + name_len]).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise BinaryIPCProtocolError(f"invalid array name UTF-8: {exc}") from exc
            offset += name_len

            dtype_code, ndim = ARRAY_META_STRUCT.unpack_from(view, offset)
            offset += ARRAY_META_STRUCT.size

            dtype = _CODE_TO_DTYPE.get(dtype_code)
            if dtype is None:
                raise BinaryIPCProtocolError(f"unknown dtype_code: {dtype_code}")

            shape_bytes_len = ndim * DIM_STRUCT.size
            if offset + shape_bytes_len > total:
                raise BinaryIPCProtocolError("truncated array shape")
            shape = (
                struct.unpack_from(f"!{ndim}I", view, offset)
                if ndim > 0
                else ()
            )
            offset += shape_bytes_len

            nbytes = math.prod(shape) * dtype.itemsize
            if offset + nbytes > total:
                raise BinaryIPCProtocolError(
                    f"truncated array data for {name!r}: need {nbytes}, have {total - offset}"
                )
            arr = np.frombuffer(
                view[offset : offset + nbytes], dtype=dtype
            ).reshape(shape).copy()
            offset += nbytes
            arrays[name] = arr

        if offset != total:
            raise BinaryIPCProtocolError(
                f"trailing bytes in frame: consumed {offset} of {total}"
            )
        return BinaryMessage(
            msg_type=msg_type,
            seq=seq,
            timestamp_ns=timestamp_ns,
            arrays=arrays,
            meta=meta,
            flags=flags,
        )


class BinaryPipeEndpoint:
    """Length-prefixed binary IPC endpoint over raw file descriptors.

    Works over OS pipes, Unix domain sockets, or subprocess stdin/stdout fds.
    """

    def __init__(
        self,
        read_fd: int | None,
        write_fd: int | None,
        *,
        max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES,
        close_fds: bool = False,
    ) -> None:
        self._read_fd = read_fd
        self._write_fd = write_fd
        self._close_fds = bool(close_fds)
        self.max_payload_bytes = int(max_payload_bytes)
        self.codec = BinaryFrameCodec(max_payload_bytes=self.max_payload_bytes)
        self._rx_buf = bytearray()
        self._rx_queue: deque[BinaryMessage] = deque()
        self._eof = False
        self._closed = False
        self._write_broken = False
        self._send_lock = threading.Lock()
        self._recv_lock = threading.Lock()
        self._close_lock = threading.Lock()
        if self._read_fd is not None:
            os.set_blocking(self._read_fd, False)
        if self._write_fd is not None:
            os.set_blocking(self._write_fd, False)

    @property
    def read_fd(self) -> int | None:
        return self._read_fd

    @property
    def write_fd(self) -> int | None:
        return self._write_fd

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def eof(self) -> bool:
        return self._eof

    def __enter__(self) -> BinaryPipeEndpoint:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def send(
        self,
        msg_type: int,
        seq: int = 0,
        timestamp_ns: int | None = None,
        arrays: Mapping[str, np.ndarray] | None = None,
        meta: Mapping[str, Any] | None = None,
        flags: int = FLAG_NONE,
        timeout_s: float | None = None,
    ) -> None:
        """Encode and write one length-prefixed binary frame."""
        if self._closed or self._write_broken or self._write_fd is None:
            raise BinaryIPCClosedError("endpoint write fd is closed")
        ts = time.monotonic_ns() if timestamp_ns is None else int(timestamp_ns)
        frame = self.codec.encode_frame(
            msg_type=msg_type,
            seq=seq,
            timestamp_ns=ts,
            arrays=arrays,
            meta=meta,
            flags=flags,
        )
        wire = FRAME_LEN_STRUCT.pack(len(frame)) + frame
        view = memoryview(wire)
        total = len(wire)
        written = 0
        deadline = None if timeout_s is None else (time.monotonic() + max(0.0, timeout_s))
        with self._send_lock:
            if self._closed or self._write_broken or self._write_fd is None:
                raise BinaryIPCClosedError("endpoint write fd is closed")
            while written < total:
                try:
                    n = os.write(self._write_fd, view[written:])
                except InterruptedError:
                    continue
                except BlockingIOError:
                    if not self._wait_writable(self._write_fd, deadline):
                        if written > 0:
                            self._write_broken = True
                        raise TimeoutError("IPC write timed out")
                    continue
                except OSError as exc:
                    if exc.errno in (errno.EPIPE, errno.EBADF, errno.ECONNRESET):
                        raise BinaryIPCClosedError(
                            f"IPC peer closed during write: {exc}"
                        ) from exc
                    raise
                if n <= 0:
                    raise BinaryIPCClosedError("IPC write returned 0 bytes")
                written += n

    @staticmethod
    def _wait_writable(fd: int, deadline: float | None = None) -> bool:
        while True:
            remaining: float | None
            if deadline is None:
                remaining = None
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return False
            try:
                _, writable, _ = select.select([], [fd], [], remaining)
                return bool(writable)
            except InterruptedError:
                continue
            except (OSError, ValueError) as exc:
                raise BinaryIPCClosedError(f"IPC write fd closed: {exc}") from exc

    def _drain_readable(self) -> None:
        """Drain all immediately readable bytes and decode complete frames."""
        if self._read_fd is None:
            raise BinaryIPCClosedError("endpoint read fd is not configured")
        while not self._eof:
            try:
                chunk = os.read(self._read_fd, 65536)
            except InterruptedError:
                continue
            except BlockingIOError:
                break
            except OSError as exc:
                if exc.errno in (errno.EBADF, errno.ECONNRESET, errno.EPIPE):
                    self._eof = True
                    break
                raise
            if not chunk:
                self._eof = True
                break
            self._rx_buf.extend(chunk)
        self._parse_buffered_frames()

    def _parse_buffered_frames(self) -> None:
        while len(self._rx_buf) >= FRAME_LEN_STRUCT.size:
            (frame_len,) = FRAME_LEN_STRUCT.unpack_from(self._rx_buf, 0)
            if frame_len == 0 or frame_len > self.max_payload_bytes:
                raise BinaryIPCProtocolError(
                    f"invalid wire frame length {frame_len} (max {self.max_payload_bytes})"
                )
            total_needed = FRAME_LEN_STRUCT.size + frame_len
            if len(self._rx_buf) < total_needed:
                break
            payload = bytes(self._rx_buf[FRAME_LEN_STRUCT.size : total_needed])
            del self._rx_buf[:total_needed]
            self._rx_queue.append(self.codec.decode_frame(payload))

    def _raise_on_eof(self) -> None:
        if self._rx_buf:
            raise BinaryIPCProtocolError(
                f"truncated frame on EOF ({len(self._rx_buf)} trailing bytes)"
            )
        raise BinaryIPCClosedError("IPC peer closed")

    def _wait_for_message(self, timeout_s: float | None) -> bool:
        """Wait until at least one complete message is queued, or timeout/EOF."""
        if self._rx_queue:
            return True
        self._drain_readable()
        if self._rx_queue:
            return True
        if self._eof:
            self._raise_on_eof()
        if timeout_s is not None and timeout_s <= 0.0:
            return False

        deadline = None if timeout_s is None else (time.monotonic() + timeout_s)
        while not self._rx_queue:
            if self._eof:
                self._raise_on_eof()
            remaining: float | None
            if deadline is None:
                remaining = None
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    return False
            try:
                readable, _, _ = select.select([self._read_fd], [], [], remaining)
            except InterruptedError:
                continue
            except (OSError, ValueError) as exc:
                raise BinaryIPCClosedError(f"IPC read fd closed: {exc}") from exc
            if not readable:
                return False
            self._drain_readable()
            if self._rx_queue:
                return True
            if self._eof:
                self._raise_on_eof()
        return True

    def recv(self, timeout_s: float | None = None) -> BinaryMessage | None:
        """Receive the next message in FIFO order."""
        if self._closed or self._read_fd is None:
            raise BinaryIPCClosedError("endpoint read fd is closed")
        with self._recv_lock:
            if self._closed or self._read_fd is None:
                raise BinaryIPCClosedError("endpoint read fd is closed")
            if not self._wait_for_message(timeout_s):
                return None
            return self._rx_queue.popleft()

    def recv_latest(
        self,
        timeout_s: float | None = None,
        *,
        coalesce_types: frozenset[int] = COALESCABLE_MSG_TYPES,
    ) -> BinaryMessage | None:
        """Receive the next message, coalescing bursts of frame/result messages.

        Older consecutive ``MSG_FRAME`` or ``MSG_RESULT`` payloads are dropped so
        only the freshest payload is returned. Control/lifecycle messages
        (``MSG_SHUTDOWN``, ``MSG_ERROR``, ``MSG_READY``, ``MSG_PING``) are never
        dropped and preserve their ordering boundary. If any coalesced frame
        carried ``FLAG_RESET``, that flag is preserved on the returned message.
        """
        if self._closed or self._read_fd is None:
            raise BinaryIPCClosedError("endpoint read fd is closed")
        with self._recv_lock:
            if self._closed or self._read_fd is None:
                raise BinaryIPCClosedError("endpoint read fd is closed")
            if not self._wait_for_message(timeout_s):
                return None
            # Drain any additional frames that arrived in the same burst.
            if not self._eof:
                self._drain_readable()
            msg = self._rx_queue.popleft()
            if msg.msg_type in coalesce_types:
                preserved_reset = msg.flags & FLAG_RESET
                while self._rx_queue and self._rx_queue[0].msg_type == msg.msg_type:
                    msg = self._rx_queue.popleft()
                    preserved_reset |= msg.flags & FLAG_RESET
                if preserved_reset and not (msg.flags & FLAG_RESET):
                    msg = BinaryMessage(
                        msg_type=msg.msg_type,
                        seq=msg.seq,
                        timestamp_ns=msg.timestamp_ns,
                        arrays=msg.arrays,
                        meta=msg.meta,
                        flags=msg.flags | FLAG_RESET,
                    )
            return msg

    def close(self) -> None:
        """Mark the endpoint closed and optionally close its underlying fds."""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            if not self._close_fds:
                return
            fds: list[int] = []
            if self._read_fd is not None:
                fds.append(self._read_fd)
            if self._write_fd is not None and self._write_fd != self._read_fd:
                fds.append(self._write_fd)
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass
