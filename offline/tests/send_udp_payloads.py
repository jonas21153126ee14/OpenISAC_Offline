"""Send deterministic UDP payloads for live communication capture tests."""

from __future__ import annotations

import argparse
import socket
import time


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--duration", type=float, default=8.0)
    parser.add_argument("--interval", type=float, default=0.005)
    parser.add_argument("--payload-bytes", type=int, default=256)
    args = parser.parse_args()
    if args.duration <= 0 or args.interval <= 0 or args.payload_bytes <= 0:
        parser.error("duration, interval, and payload-bytes must be positive")
    if not 1 <= args.port <= 65535:
        parser.error("port must be in the range 1..65535")

    destination = (args.host, args.port)
    deadline = time.monotonic() + args.duration
    sent = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        while time.monotonic() < deadline:
            sequence = sent.to_bytes(8, "little")
            payload = sequence + bytes(
                ((sent + index) & 0xFF)
                for index in range(max(0, args.payload_bytes - len(sequence)))
            )
            udp.sendto(payload, destination)
            sent += 1
            time.sleep(args.interval)
    print(f"sent_datagrams={sent}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
