# multi2uni

A small multicast-to-unicast UDP relay. It joins an IPv4 multicast group, and
every datagram that arrives is sent unchanged to a unicast `host:port`.

- Python 3.10+, standard library only at runtime
- Settings come from command-line options or environment variables (the
  command line wins)
- Runs in the foreground, logs to stderr, and stops cleanly on SIGTERM/SIGINT,
  so it fits systemd, Docker or a plain terminal

## Install

With [Poetry](https://python-poetry.org/) for development:

```bash
poetry install --with test,dev   # runtime + pytest + ruff/mypy
poetry run multi2uni --help
```

Dependencies are split into groups so the runtime stays clean:

| Group | Contents | Installed by default? |
|---|---|---|
| main | runtime dependencies (none: stdlib only) | yes |
| `test` | pytest | no, add `--with test` |
| `dev` | ruff, mypy | no, add `--with dev` |

A plain `poetry install`, `poetry build`, or `poetry export --only main`
never pulls in the test or dev tools.

As a system tool on a connected host, with pipx:

```bash
sudo PIPX_HOME=/opt/pipx PIPX_BIN_DIR=/usr/local/bin pipx install git+https://github.com/jnaujok/multi2uni
```

You can also run it with no install at all: `python3 -m multi2uni` from the
`src` folder.

## Airgapped deploy (wheelhouse)

On a connected machine with Poetry and the
[export plugin](https://github.com/python-poetry/poetry-plugin-export):

```bash
scripts/build-wheelhouse.sh            # writes ./wheelhouse
```

That builds the multi2uni wheel, exports the main group's locked
requirements (test and dev groups excluded), builds wheels for them, and
writes `SHA256SUMS`. Today the wheelhouse is a single pure-Python wheel plus
an empty `requirements.txt`, so it installs on any Python 3.10+ regardless of
OS or CPU.

Copy the `wheelhouse` folder across, then on the airgapped host:

```bash
cd wheelhouse && sha256sum -c SHA256SUMS && cd ..
python3 -m venv /opt/multi2uni
/opt/multi2uni/bin/pip install --no-index --find-links wheelhouse multi2uni
sudo ln -s /opt/multi2uni/bin/multi2uni /usr/local/bin/multi2uni
```

If compiled dependencies are ever added, build the wheelhouse on a machine
with the same OS, CPU architecture and Python version as the target.

## Usage

```bash
multi2uni --group 239.1.2.3 --port 5000 --target-host 192.168.1.50 --target-port 6000
```

The same thing with environment variables:

```bash
M2U_GROUP=239.1.2.3 M2U_PORT=5000 M2U_TARGET_HOST=192.168.1.50 M2U_TARGET_PORT=6000 multi2uni
```

| Option | Env var | Meaning |
|---|---|---|
| `-g, --group` | `M2U_GROUP` | Multicast group to join (required) |
| `-p, --port` | `M2U_PORT` | Multicast UDP port (required) |
| `-i, --iface` | `M2U_IFACE` | Interface to join on, by name (`eth0`) or local IPv4 address. Default: the kernel picks, by routing table |
| `-t, --target-host` | `M2U_TARGET_HOST` | Unicast destination host name or IP (required) |
| `-T, --target-port` | `M2U_TARGET_PORT` | Unicast destination port (required) |
| `-s, --source` | `M2U_SOURCE` | Local `addr[:port]` to send from. Default: any |
| `--rcvbuf` | `M2U_RCVBUF` | Receive socket buffer in bytes, for bursty feeds |
| `--stats-interval` | `M2U_STATS_INTERVAL` | Log packet and byte counters every N seconds (0 = off) |
| `-l, --log-level` | `M2U_LOG_LEVEL` | `DEBUG`, `INFO` (default), `WARNING` or `ERROR`. `DEBUG` logs every packet |

Notes:

- Joining by interface name uses Linux's `ip_mreqn`. On other systems, pass
  the interface's IPv4 address instead.
- If you have more than one network interface, set `--iface`. Without it, the
  group is joined on whichever interface the kernel routes `224.0.0.0/4` to.
- The target host name is resolved once at startup.
- IPv4 only.

## Run as a systemd service

Single instance:

```bash
sudo cp systemd/multi2uni.env.example /etc/default/multi2uni   # then edit it
sudo cp systemd/multi2uni.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now multi2uni
journalctl -u multi2uni -f
```

Several relays from one host, with the template unit:

```bash
sudo mkdir -p /etc/multi2uni
sudo cp systemd/multi2uni.env.example /etc/multi2uni/feed-a.env   # then edit it
sudo cp systemd/multi2uni@.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now multi2uni@feed-a
```

Both units expect the `multi2uni` command at `/usr/local/bin/multi2uni`; edit
`ExecStart` if yours is elsewhere. They run as an unprivileged dynamic user,
which is enough as long as the ports are 1024 or higher.

## Test

```bash
poetry install --with test,dev
poetry run pytest
poetry run ruff check
poetry run mypy
```

The tests include an end-to-end check that sends multicast on the loopback
interface and confirms each datagram arrives at a unicast socket unchanged.

## License

MIT
