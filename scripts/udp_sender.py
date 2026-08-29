#!/usr/bin/env python3
"""Send deterministic user payloads to the OpenISAC BS UDP input."""

from __future__ import annotations

import argparse
import socket
import struct
import time


MAGIC = b"OISACUDP"
HEADER = struct.Struct("<8sQQ")  # magic, sender sequence, monotonic timestamp


def build_payload(sequence: int, payload_bytes: int) -> bytes:
    header = HEADER.pack(MAGIC, sequence, time.monotonic_ns())
    remaining = payload_bytes - len(header)
    body = bytes(((sequence + index) & 0xFF) for index in range(remaining))
    return header + body


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=50000)
    parser.add_argument("--duration", type=float, default=30.0,
                        help="seconds; 0 runs until Ctrl+C")
    parser.add_argument("--interval", type=float, default=0.02)
    parser.add_argument("--payload-bytes", type=int, default=256)
    args = parser.parse_args()

    if not 1 <= args.port <= 65535:
        parser.error("port must be in 1..65535")
    if args.duration < 0 or args.interval <= 0:
        parser.error("duration must be >= 0 and interval must be > 0")
    if not HEADER.size <= args.payload_bytes <= 65507:
        parser.error(f"payload-bytes must be in {HEADER.size}..65507")

    destination = (args.host, args.port)
    started = time.monotonic()
    deadline = None if args.duration == 0 else started + args.duration
    next_send = started
    sent = 0

    print(
        f"destination={args.host}:{args.port} interval={args.interval}s "
        f"payload_bytes={args.payload_bytes}"
    )
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            while deadline is None or time.monotonic() < deadline:
                udp.sendto(build_payload(sent, args.payload_bytes), destination)
                sent += 1
                next_send += args.interval
                delay = next_send - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                else:
                    next_send = time.monotonic()
    except KeyboardInterrupt:
        pass

    elapsed = time.monotonic() - started
    print(f"sent_datagrams={sent} elapsed_s={elapsed:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
