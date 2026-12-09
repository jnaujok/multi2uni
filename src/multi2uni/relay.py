"""Listen on an IPv4 multicast group and forward every datagram to a unicast UDP address."""

from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import signal
import socket
import struct
import sys
import time
from dataclasses import dataclass

log = logging.getLogger("multi2uni")

MAX_DATAGRAM = 65535

# Environment variable names, all overridable on the command line.
ENV = {
    "group": "M2U_GROUP",
    "port": "M2U_PORT",
    "iface": "M2U_IFACE",
    "target_host": "M2U_TARGET_HOST",
    "target_port": "M2U_TARGET_PORT",
    "source": "M2U_SOURCE",
    "rcvbuf": "M2U_RCVBUF",
    "stats_interval": "M2U_STATS_INTERVAL",
    "log_level": "M2U_LOG_LEVEL",
}


@dataclass
class Config:
    group: str
    port: int
    target_host: str
    target_port: int
    iface: str | None = None
    source: str | None = None
    rcvbuf: int | None = None
    stats_interval: float = 0.0
    log_level: str = "INFO"


def _env(key: str, default: str | None = None) -> str | None:
    value = os.environ.get(ENV[key])
    return value if value not in (None, "") else default


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="multi2uni",
        description=(
            "Join an IPv4 multicast group and republish every UDP datagram "
            "received on it to a unicast host:port. Every option can also be "
            "set by environment variable; command-line values win."
        ),
    )
    p.add_argument("-g", "--group", default=_env("group"),
                   help=f"multicast group address to join [env {ENV['group']}]")
    p.add_argument("-p", "--port", type=int, default=_env("port"),
                   help=f"multicast UDP port [env {ENV['port']}]")
    p.add_argument("-i", "--iface", default=_env("iface"),
                   help=("interface to join the group on, as a name (eth0) or a local "
                         f"IPv4 address; default lets the kernel choose [env {ENV['iface']}]"))
    p.add_argument("-t", "--target-host", default=_env("target_host"),
                   help=f"unicast destination host or IP [env {ENV['target_host']}]")
    p.add_argument("-T", "--target-port", type=int, default=_env("target_port"),
                   help=f"unicast destination port [env {ENV['target_port']}]")
    p.add_argument("-s", "--source", default=_env("source"),
                   help=("local address[:port] to send from; default is any "
                         f"[env {ENV['source']}]"))
    p.add_argument("--rcvbuf", type=int, default=_env("rcvbuf"),
                   help=f"receive socket buffer size in bytes [env {ENV['rcvbuf']}]")
    p.add_argument("--stats-interval", type=float, default=_env("stats_interval", "0"),
                   help=("log packet/byte counters every N seconds; 0 disables "
                         f"[env {ENV['stats_interval']}]"))
    p.add_argument("-l", "--log-level", default=_env("log_level", "INFO"),
                   choices=["DEBUG", "INFO", "WARNING", "ERROR"], type=str.upper,
                   help=f"logging level (default INFO) [env {ENV['log_level']}]")
    return p


def parse_config(argv: list[str] | None = None) -> Config:
    parser = build_parser()
    args = parser.parse_args(argv)

    missing = [name for name in ("group", "port", "target_host", "target_port")
               if getattr(args, name) in (None, "")]
    if missing:
        parser.error("missing required setting(s): " + ", ".join(
            f"--{m.replace('_', '-')} / {ENV[m]}" for m in missing))

    try:
        port, target_port = int(args.port), int(args.target_port)
        rcvbuf = int(args.rcvbuf) if args.rcvbuf not in (None, "") else None
        stats = float(args.stats_interval)
    except ValueError as exc:
        parser.error(f"invalid number: {exc}")

    try:
        group = ipaddress.IPv4Address(args.group)
    except ValueError:
        parser.error(f"group {args.group!r} is not an IPv4 address")
    if not group.is_multicast:
        parser.error(f"group {group} is not a multicast address (224.0.0.0/4)")
    for name, value in (("port", port), ("target-port", target_port)):
        if not 0 < value < 65536:
            parser.error(f"--{name} {value} is out of range 1-65535")

    return Config(
        group=str(group), port=port, target_host=args.target_host,
        target_port=target_port, iface=args.iface or None,
        source=args.source or None, rcvbuf=rcvbuf, stats_interval=stats,
        log_level=args.log_level,
    )


def _membership_request(group: str, iface: str | None) -> bytes:
    """Build the IP_ADD_MEMBERSHIP argument for a group on an interface."""
    group_b = socket.inet_aton(group)
    if not iface:
        return group_b + struct.pack("=I", socket.INADDR_ANY)
    try:
        ipaddress.IPv4Address(iface)
    except ValueError:
        # Interface name: use struct ip_mreqn (Linux) with the interface index.
        index = socket.if_nametoindex(iface)
        return group_b + struct.pack("=I", socket.INADDR_ANY) + struct.pack("=i", index)
    return group_b + socket.inet_aton(iface)


def open_receiver(cfg: Config) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass
    if cfg.rcvbuf:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, cfg.rcvbuf)
    # Binding to the group address (not 0.0.0.0) keeps out traffic for other
    # groups that happen to use the same port. Fall back where unsupported.
    try:
        sock.bind((cfg.group, cfg.port))
    except OSError:
        sock.bind(("", cfg.port))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                    _membership_request(cfg.group, cfg.iface))
    return sock


def open_sender(cfg: Config) -> tuple[socket.socket, tuple[str, int]]:
    infos = socket.getaddrinfo(cfg.target_host, cfg.target_port,
                               socket.AF_INET, socket.SOCK_DGRAM)
    target = infos[0][4]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    if cfg.source:
        host, _, sport = cfg.source.partition(":")
        sock.bind((host, int(sport) if sport else 0))
    return sock, (str(target[0]), int(target[1]))


class Stopper:
    def __init__(self) -> None:
        self.stop = False

    def __call__(self, signum, _frame) -> None:
        log.info("received signal %d, shutting down", signum)
        self.stop = True


def run(cfg: Config) -> int:
    rx = open_receiver(cfg)
    tx, target = open_sender(cfg)
    rx.settimeout(1.0)

    stopper = Stopper()
    signal.signal(signal.SIGTERM, stopper)
    signal.signal(signal.SIGINT, stopper)

    log.info("relaying %s:%d (iface %s) -> %s:%d",
             cfg.group, cfg.port, cfg.iface or "default", target[0], target[1])

    packets = bytes_ = errors = 0
    last_stats = time.monotonic()
    buf = bytearray(MAX_DATAGRAM)
    view = memoryview(buf)
    try:
        while not stopper.stop:
            try:
                n, sender = rx.recvfrom_into(buf)
            except TimeoutError:
                n = -1
            except InterruptedError:
                continue
            if n >= 0:
                try:
                    tx.sendto(view[:n], target)
                    packets += 1
                    bytes_ += n
                    log.debug("%s:%d -> %d bytes", sender[0], sender[1], n)
                except OSError as exc:
                    errors += 1
                    log.warning("send to %s:%d failed: %s", target[0], target[1], exc)
            if cfg.stats_interval > 0 and time.monotonic() - last_stats >= cfg.stats_interval:
                log.info("stats: %d packets, %d bytes, %d send errors", packets, bytes_, errors)
                last_stats = time.monotonic()
    finally:
        rx.close()
        tx.close()
    log.info("stopped after %d packets, %d bytes, %d send errors", packets, bytes_, errors)
    return 0


def main(argv: list[str] | None = None) -> int:
    cfg = parse_config(argv)
    logging.basicConfig(level=cfg.log_level,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        return run(cfg)
    except OSError as exc:
        log.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
