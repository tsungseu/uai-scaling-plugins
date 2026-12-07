# @file readers.py
# @brief Inspect replay inputs without modifying sources.
# @author Tsung XU
# @date 2026-10-21T15:42:04+08:00
from __future__ import annotations
from pathlib import Path
import struct
from .common import ReplayError


def camera_times(path):
    result = []
    with Path(path).open() as f:
        for index, line in enumerate(f):
            fields = line.strip().split(",")
            if len(fields) != 2 or int(fields[0]) != index:
                raise ReplayError(f"non-contiguous camera frame index: {path}:{index + 1}")
            ns = int(fields[1]) * 1000
            if result and ns <= result[-1]:
                raise ReplayError(f"non-monotonic camera timestamp: {path}:{index + 1}")
            result.append(ns)
    if not result:
        raise ReplayError(f"empty camera CSV: {path}")
    return result


def pcap_records(path, prefix=None):
    """Yield offset, integer epoch ns, captured bytes, original length, link type."""
    with Path(path).open("rb") as f:
        header = f.read(24)
        formats = {b"\xd4\xc3\xb2\xa1": ("<", 1000), b"\xa1\xb2\xc3\xd4": (">", 1000),
                   b"\x4d\x3c\xb2\xa1": ("<", 1), b"\xa1\xb2\x3c\x4d": (">", 1)}
        if len(header) != 24 or header[:4] not in formats:
            raise ReplayError(f"unsupported/truncated classic PCAP: {path}")
        endian, factor = formats[header[:4]]
        major, minor, _, _, snaplen, link = struct.unpack(endian + "HHiIII", header[4:])
        if (major, minor) != (2, 4) or snaplen == 0:
            raise ReplayError(f"invalid PCAP header: {path}")
        size = Path(path).stat().st_size
        while True:
            offset = f.tell()
            raw = f.read(16)
            if not raw:
                break
            if len(raw) != 16:
                raise ReplayError(f"truncated PCAP record: {path}@{offset}")
            sec, fraction, caplen, origlen = struct.unpack(endian + "IIII", raw)
            if caplen > snaplen or caplen > origlen or f.tell() + caplen > size or fraction * factor >= 1_000_000_000:
                raise ReplayError(f"invalid PCAP record length/time: {path}@{offset}")
            data = f.read(caplen if prefix is None else min(caplen, prefix))
            f.seek(caplen - len(data), 1)
            yield offset, sec * 1_000_000_000 + fraction * factor, data, origlen, link


def udp_payload(frame, link=1):
    if link != 1 or len(frame) < 14:
        return None
    eth, ip = struct.unpack_from(">H", frame, 12)[0], 14
    while eth in (0x8100, 0x88A8):
        if len(frame) < ip + 4:
            return None
        eth = struct.unpack_from(">H", frame, ip + 2)[0]
        ip += 4
    if eth != 0x0800 or len(frame) < ip + 20 or frame[ip] >> 4 != 4:
        return None
    flags = struct.unpack_from(">H", frame, ip + 6)[0]
    if flags & 0x3FFF:  # Fragmented datagram: must be reassembled before decoding.
        return {"fragment": True}
    ihl = (frame[ip] & 15) * 4
    u = ip + ihl
    if ihl < 20 or len(frame) < u + 8 or frame[ip + 9] != 17:
        return None
    sp, dp, length, _ = struct.unpack_from(">HHHH", frame, u)
    if length < 8:
        raise ReplayError("invalid UDP length")
    return {"fragment": False, "source_port": sp, "dest_port": dp,
            "declared_length": length - 8, "payload": frame[u + 8:u + length]}
