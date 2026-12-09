import socket
import struct
import threading
import time

import pytest

from multi2uni import relay


def test_cli_overrides_env(monkeypatch):
    monkeypatch.setenv("M2U_GROUP", "239.1.1.1")
    monkeypatch.setenv("M2U_PORT", "5000")
    monkeypatch.setenv("M2U_TARGET_HOST", "10.0.0.1")
    monkeypatch.setenv("M2U_TARGET_PORT", "6000")
    cfg = relay.parse_config(["--port", "5001"])
    assert cfg.group == "239.1.1.1"
    assert cfg.port == 5001
    assert cfg.target_host == "10.0.0.1"
    assert cfg.target_port == 6000


def test_missing_settings_exit(monkeypatch):
    for name in relay.ENV.values():
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit):
        relay.parse_config(["--group", "239.1.1.1"])


def test_rejects_non_multicast_group():
    with pytest.raises(SystemExit):
        relay.parse_config(["-g", "10.1.1.1", "-p", "5000", "-t", "x", "-T", "1"])


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_relays_multicast_to_unicast():
    group, mport = "239.255.42.99", _free_port()

    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.bind(("127.0.0.1", 0))
    sink.settimeout(3)
    tport = sink.getsockname()[1]

    cfg = relay.Config(group=group, port=mport, target_host="127.0.0.1",
                       target_port=tport, iface="lo")
    stopper_holder = {}
    orig_signal = relay.signal.signal

    def fake_signal(sig, handler):
        stopper_holder["s"] = handler  # signal() only works on the main thread

    relay.signal.signal = fake_signal
    try:
        t = threading.Thread(target=relay.run, args=(cfg,), daemon=True)
        t.start()
        time.sleep(0.3)

        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton("127.0.0.1"))
        tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack("b", 1))
        payloads = [b"hello", b"\x00\x01binary\xff", b"x" * 8000]
        for p in payloads:
            tx.sendto(p, (group, mport))

        received = [sink.recvfrom(65535)[0] for _ in payloads]
        assert received == payloads
    finally:
        stopper_holder["s"].stop = True
        t.join(timeout=3)
        relay.signal.signal = orig_signal
        sink.close()
