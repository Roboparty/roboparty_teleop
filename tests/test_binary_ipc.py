from __future__ import annotations

import errno
import os
import select
import struct

import numpy as np
import pytest

from roboparty_teleop.runtime.binary_ipc import (
    BinaryFrameCodec,
    BinaryIPCClosedError,
    BinaryIPCProtocolError,
    BinaryPipeEndpoint,
    DEFAULT_MAX_PAYLOAD_BYTES,
    FIXED_HEADER_SIZE,
    FLAG_NONE,
    FLAG_RESET,
    FRAME_LEN_STRUCT,
    HEADER_STRUCT,
    MAGIC,
    MSG_ERROR,
    MSG_FRAME,
    MSG_PING,
    MSG_READY,
    MSG_RESULT,
    MSG_SHUTDOWN,
)


def test_codec_roundtrip_all_dtypes_and_shapes():
    codec = BinaryFrameCodec()
    arrays = {
        "f32": np.array([[1.25, -2.5], [3.0, 4.5]], dtype=np.float32),
        "f64": np.array([1e-9, 1e9], dtype=np.float64),
        "f16": np.array([0.5, -1.0], dtype=np.float16),
        "i8": np.array([-128, 127], dtype=np.int8),
        "i16": np.array([-32000, 32000], dtype=np.int16),
        "i32": np.array([-100000, 100000], dtype=np.int32),
        "i64": np.array([-(1 << 50), 1 << 50], dtype=np.int64),
        "u8": np.array([0, 255], dtype=np.uint8),
        "u16": np.array([0, 65535], dtype=np.uint16),
        "u32": np.array([0, 1 << 31], dtype=np.uint32),
        "u64": np.array([0, 1 << 60], dtype=np.uint64),
        "flag": np.array([True, False, True], dtype=np.bool_),
        "scalar_0d": np.array(3.25, dtype=np.float32),
        "empty_2d": np.empty((0, 3), dtype=np.float32),
        "noncontig": np.arange(12, dtype=np.float64).reshape(3, 4)[:, ::2],
    }
    meta = {"channel": "body", "note": "zero-pickle-αβγ", "count": 42, "ok": True}

    frame = codec.encode_frame(
        MSG_FRAME,
        seq=99,
        timestamp_ns=1234567890,
        arrays=arrays,
        meta=meta,
        flags=FLAG_RESET,
    )
    assert frame[:4] == MAGIC

    msg = codec.decode_frame(frame)
    assert msg.msg_type == MSG_FRAME
    assert msg.seq == 99
    assert msg.timestamp_ns == 1234567890
    assert msg.flags == FLAG_RESET
    assert msg.meta == meta
    assert set(msg.arrays.keys()) == set(arrays.keys())
    for key, expected in arrays.items():
        actual = msg.arrays[key]
        assert actual.dtype == expected.dtype
        assert actual.shape == expected.shape
        assert np.array_equal(actual, expected)
        assert actual.flags.writeable


@pytest.mark.parametrize(
    "msg_type",
    [MSG_READY, MSG_FRAME, MSG_RESULT, MSG_ERROR, MSG_SHUTDOWN, MSG_PING],
)
def test_codec_supports_all_message_types(msg_type: int):
    codec = BinaryFrameCodec()
    frame = codec.encode_frame(msg_type, seq=7, timestamp_ns=42)
    msg = codec.decode_frame(frame)
    assert msg.msg_type == msg_type
    assert msg.seq == 7
    assert msg.timestamp_ns == 42
    assert msg.flags == FLAG_NONE
    assert msg.arrays == {}
    assert msg.meta == {}


def test_codec_rejects_unsupported_dtypes_and_invalid_inputs():
    codec = BinaryFrameCodec()
    with pytest.raises(BinaryIPCProtocolError, match="unsupported numpy dtype"):
        codec.encode_frame(
            MSG_FRAME,
            seq=1,
            timestamp_ns=1,
            arrays={"obj": np.array([{"a": 1}], dtype=object)},
        )
    with pytest.raises(BinaryIPCProtocolError, match="unsupported msg_type"):
        codec.encode_frame(99, seq=1, timestamp_ns=1)
    with pytest.raises(BinaryIPCProtocolError, match="flags out of uint8 range"):
        codec.encode_frame(MSG_FRAME, seq=1, timestamp_ns=1, flags=256)
    with pytest.raises(BinaryIPCProtocolError, match="non-negative"):
        codec.encode_frame(MSG_FRAME, seq=-1, timestamp_ns=1)


def test_codec_enforces_4mib_and_custom_payload_limits():
    assert DEFAULT_MAX_PAYLOAD_BYTES == 4 * 1024 * 1024
    default_codec = BinaryFrameCodec()
    oversized = np.zeros((DEFAULT_MAX_PAYLOAD_BYTES // 4 + 1,), dtype=np.float32)
    with pytest.raises(BinaryIPCProtocolError, match="exceeds max_payload_bytes"):
        default_codec.encode_frame(MSG_FRAME, seq=1, timestamp_ns=1, arrays={"x": oversized})

    small_codec = BinaryFrameCodec(max_payload_bytes=128)
    with pytest.raises(BinaryIPCProtocolError, match="exceeds max_payload_bytes"):
        small_codec.encode_frame(
            MSG_FRAME,
            seq=1,
            timestamp_ns=1,
            arrays={"x": np.zeros(64, dtype=np.float32)},
        )

    valid_large = default_codec.encode_frame(
        MSG_FRAME,
        seq=1,
        timestamp_ns=1,
        arrays={"x": np.zeros(64, dtype=np.float32)},
    )
    with pytest.raises(BinaryIPCProtocolError, match="exceeds max_payload_bytes"):
        small_codec.decode_frame(valid_large)


def test_codec_rejects_corrupted_and_truncated_frames():
    codec = BinaryFrameCodec()
    valid = codec.encode_frame(
        MSG_FRAME,
        seq=1,
        timestamp_ns=10,
        arrays={"q": np.array([1.0, 2.0], dtype=np.float32)},
        meta={"k": "v"},
    )

    with pytest.raises(BinaryIPCProtocolError, match="truncated frame header"):
        codec.decode_frame(valid[: FIXED_HEADER_SIZE - 1])

    with pytest.raises(BinaryIPCProtocolError, match="invalid binary IPC magic"):
        codec.decode_frame(b"BAD!" + valid[4:])

    with pytest.raises(BinaryIPCProtocolError, match="trailing bytes"):
        codec.decode_frame(valid + b"\x00")

    with pytest.raises(BinaryIPCProtocolError, match="truncated array data"):
        codec.decode_frame(valid[:-1])

    # Metadata that decodes to a JSON list instead of a dict
    bad_meta = b"[1,2,3]"
    bad_meta_frame = (
        HEADER_STRUCT.pack(MAGIC, MSG_FRAME, 0, len(bad_meta), 0, 1)
        + struct.pack("!Q", 10)
        + bad_meta
    )
    with pytest.raises(BinaryIPCProtocolError, match="must decode to a dict"):
        codec.decode_frame(bad_meta_frame)


def test_pipe_endpoint_recv_latest_coalesces_and_preserves_control_boundaries():
    r_fd, w_fd = os.pipe()
    reader = BinaryPipeEndpoint(r_fd, None, close_fds=True)
    writer = BinaryPipeEndpoint(None, w_fd, close_fds=True)
    try:
        for seq in range(1, 6):
            writer.send(
                MSG_FRAME,
                seq=seq,
                timestamp_ns=seq * 1000,
                arrays={"q": np.array([float(seq)], dtype=np.float32)},
            )
        writer.send(MSG_PING, seq=50, timestamp_ns=50000, meta={"tag": "mid"})
        for seq in range(6, 11):
            writer.send(
                MSG_FRAME,
                seq=seq,
                timestamp_ns=seq * 1000,
                arrays={"q": np.array([float(seq)], dtype=np.float32)},
            )
        writer.send(MSG_SHUTDOWN, seq=0, timestamp_ns=99999)

        first = reader.recv_latest(timeout_s=0.5)
        assert first is not None
        assert first.msg_type == MSG_FRAME
        assert first.seq == 5
        assert float(first.arrays["q"][0]) == 5.0

        ping = reader.recv_latest(timeout_s=0.5)
        assert ping is not None
        assert ping.msg_type == MSG_PING
        assert ping.seq == 50
        assert ping.meta == {"tag": "mid"}

        second = reader.recv_latest(timeout_s=0.5)
        assert second is not None
        assert second.msg_type == MSG_FRAME
        assert second.seq == 10
        assert float(second.arrays["q"][0]) == 10.0

        shutdown = reader.recv_latest(timeout_s=0.5)
        assert shutdown is not None
        assert shutdown.msg_type == MSG_SHUTDOWN

        # No more messages -> timeout returns None
        assert reader.recv_latest(timeout_s=0.0) is None
        assert reader.recv(timeout_s=0.01) is None
    finally:
        writer.close()
        reader.close()


def test_pipe_endpoint_partial_writes_and_eof_behavior():
    r_fd, w_fd = os.pipe()
    reader = BinaryPipeEndpoint(r_fd, None, close_fds=True)
    codec = BinaryFrameCodec()
    try:
        frame = codec.encode_frame(
            MSG_RESULT,
            seq=3,
            timestamp_ns=300,
            arrays={"v": np.array([1.0, 2.0, 3.0], dtype=np.float32)},
        )
        wire = FRAME_LEN_STRUCT.pack(len(frame)) + frame
        # Write byte-by-byte / in chunks to verify reassembly
        os.write(w_fd, wire[:5])
        assert reader.recv(timeout_s=0.0) is None
        os.write(w_fd, wire[5:17])
        assert reader.recv(timeout_s=0.0) is None
        os.write(w_fd, wire[17:])

        msg = reader.recv(timeout_s=0.5)
        assert msg is not None
        assert msg.msg_type == MSG_RESULT
        assert msg.seq == 3
        assert np.allclose(msg.arrays["v"], [1.0, 2.0, 3.0])

        # Clean EOF raises BinaryIPCClosedError
        os.close(w_fd)
        w_fd = -1
        with pytest.raises(BinaryIPCClosedError):
            reader.recv(timeout_s=0.5)
    finally:
        if w_fd >= 0:
            os.close(w_fd)
        reader.close()


def test_pipe_endpoint_truncated_frame_on_eof_raises_protocol_error():
    r_fd, w_fd = os.pipe()
    reader = BinaryPipeEndpoint(r_fd, None, close_fds=True)
    try:
        # Write length prefix promising 100 bytes, then only 10 bytes and close.
        os.write(w_fd, FRAME_LEN_STRUCT.pack(100) + b"0123456789")
        os.close(w_fd)
        w_fd = -1
        with pytest.raises(BinaryIPCProtocolError, match="truncated frame on EOF"):
            reader.recv(timeout_s=0.5)
    finally:
        if w_fd >= 0:
            os.close(w_fd)
        reader.close()


def test_pipe_endpoint_rejects_oversized_wire_length_and_epipe():
    r_fd, w_fd = os.pipe()
    reader = BinaryPipeEndpoint(r_fd, None, max_payload_bytes=128, close_fds=True)
    try:
        os.write(w_fd, FRAME_LEN_STRUCT.pack(256))
        with pytest.raises(BinaryIPCProtocolError, match="invalid wire frame length"):
            reader.recv(timeout_s=0.5)
    finally:
        os.close(w_fd)
        reader.close()

    r_fd2, w_fd2 = os.pipe()
    os.close(r_fd2)
    writer = BinaryPipeEndpoint(None, w_fd2, close_fds=True)
    try:
        with pytest.raises(BinaryIPCClosedError):
            writer.send(MSG_FRAME, seq=1, timestamp_ns=1)
    finally:
        writer.close()


def test_pipe_endpoint_retries_eintr_and_eagain(monkeypatch: pytest.MonkeyPatch):
    r_fd, w_fd = os.pipe()
    reader = BinaryPipeEndpoint(r_fd, None, close_fds=True)
    writer = BinaryPipeEndpoint(None, w_fd, close_fds=True)
    try:
        real_write = os.write
        real_read = os.read
        real_select = select.select
        write_attempts = {"n": 0}
        read_attempts = {"n": 0}
        select_attempts = {"n": 0}

        def flaky_write(fd: int, data: bytes | memoryview) -> int:
            if fd == w_fd:
                write_attempts["n"] += 1
                if write_attempts["n"] == 1:
                    raise InterruptedError(errno.EINTR, "interrupted")
                if write_attempts["n"] == 2:
                    raise BlockingIOError(errno.EAGAIN, "try again")
            return real_write(fd, data)

        def flaky_read(fd: int, n: int) -> bytes:
            if fd == r_fd:
                read_attempts["n"] += 1
                if read_attempts["n"] == 1:
                    raise InterruptedError(errno.EINTR, "interrupted")
            return real_read(fd, n)

        def flaky_select(rlist, wlist, xlist, *args):
            select_attempts["n"] += 1
            if select_attempts["n"] == 1:
                raise InterruptedError(errno.EINTR, "interrupted")
            return real_select(rlist, wlist, xlist, *args)

        monkeypatch.setattr(os, "write", flaky_write)
        monkeypatch.setattr(os, "read", flaky_read)
        monkeypatch.setattr(select, "select", flaky_select)

        writer.send(
            MSG_FRAME,
            seq=42,
            timestamp_ns=4200,
            arrays={"a": np.array([7.0], dtype=np.float32)},
        )
        msg = reader.recv(timeout_s=0.5)
        assert msg is not None
        assert msg.seq == 42
        assert float(msg.arrays["a"][0]) == 7.0
        assert write_attempts["n"] >= 3
        assert read_attempts["n"] >= 2
    finally:
        writer.close()
        reader.close()


def test_pipe_endpoint_recv_latest_preserves_flag_reset_across_coalesce():
    r_fd, w_fd = os.pipe()
    reader = BinaryPipeEndpoint(r_fd, None, close_fds=True)
    writer = BinaryPipeEndpoint(None, w_fd, close_fds=True)
    try:
        writer.send(MSG_FRAME, seq=1, timestamp_ns=100, flags=FLAG_RESET)
        writer.send(MSG_FRAME, seq=2, timestamp_ns=200, flags=FLAG_NONE)
        writer.send(MSG_FRAME, seq=3, timestamp_ns=300, flags=FLAG_NONE)

        msg = reader.recv_latest(timeout_s=0.5)
        assert msg is not None
        assert msg.seq == 3
        assert msg.flags & FLAG_RESET
    finally:
        writer.close()
        reader.close()


def test_pipe_endpoint_send_timeout_on_full_pipe():
    r_fd, w_fd = os.pipe()
    writer = BinaryPipeEndpoint(None, w_fd, close_fds=True)
    try:
        payload = {"buf": np.zeros(8192, dtype=np.float32)}  # 32 KiB per frame
        with pytest.raises(TimeoutError):
            for seq in range(1, 64):
                writer.send(MSG_FRAME, seq=seq, timestamp_ns=seq, arrays=payload, timeout_s=0.02)
    finally:
        writer.close()
        os.close(r_fd)
