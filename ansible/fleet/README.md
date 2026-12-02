# Fleet health

Ansible probes each machine every two minutes and writes one JSON report.
The quickshell bar reads the report and shows one dot per machine:
green = healthy, yellow = warning, red = error, grey = offline, hollow grey =
the report is out of date. Hover a dot to see the machine's readings and the
result of every check.

| File | Purpose |
|---|---|
| `inventory.yml` | The machines. One dot each, in this order. |
| `group_vars/all.yml` | **The checks and their thresholds**, the run interval, the paths. |
| `host_vars/<machine>.yml` | Threshold overrides for one machine (`fleet_check_overrides`). |
| `files/fleet-probe.py` | Runs on each machine and prints its measurements. Standard library only. |
| `filter_plugins/fleet.py` | Applies the checks to the measurements and builds the report. |
| `health.yml` | Probe every machine, write the report. The timer runs this. |
| `setup.yml` | Install the probe with root access on the machines, and the timer here. |
| `tests/` | Unit tests for the probe and the report. No machine is contacted. |

The bar side is in `~/dotfiles/quickshell`: `services/Fleet.qml`,
`modules/bar/FleetDots.qml`, `modules/fleet/`.

## Commands

Your shell exports `ANSIBLE_CONFIG` for the global config, so name this one:

```sh
cd ~/dotfiles/ansible/fleet
export ANSIBLE_CONFIG=ansible.cfg

ansible-playbook health.yml                 # one run now
ansible-playbook setup.yml --tags probe     # install or update the root probe (asks for each machine's sudo password)
ansible-playbook setup.yml --tags timer     # install or update the timer on this machine
uv run --no-project --with pytest --with pyyaml pytest tests

systemctl --user status fleet-health.timer fleet-health.service
qs ipc call fleet toggle archlinux          # open a machine's panel from a keybind
```

Run `setup.yml --tags probe` again after you change `files/fleet-probe.py`.
Until you do, each machine shows the warning "Probe: out of date".

## Add a machine

1. Make sure `ssh <name>` works with a key and without a prompt.
2. Add the name to `inventory.yml`.
3. Run `ansible-playbook setup.yml --tags probe --limit <name>`.

The probe reads Linux `/proc` and `/sys`. It does not support macOS.

## Add or change a check

Edit `fleet_checks` in `group_vars/all.yml`. A check names one probe metric and
the values at which it becomes a warning or an error. To see the metrics a
machine reports, run `ssh <name> sudo -n /usr/local/sbin/fleet-probe | jq .samples`.
A new metric needs a collector in `files/fleet-probe.py`.

## Root access

SMART health, CPU power (RAPL) and whole-machine power (BMC) need root.
`setup.yml` installs a root-owned copy of the probe at
`/usr/local/sbin/fleet-probe` and a sudoers rule that lets the login user run
that one command, with no arguments, without a password. The probe takes no
input, so the rule gives no other root access. On a machine without the rule
the probe runs as the login user, the root-only checks show as "n/a", and the
"Probe" check is a warning.

## Probe output

```json
{"schema": 1, "probe_sha256": "…", "privileged": true,
 "info": {"hostname": "…", "os": "…", "kernel": "…", "cpu": "…"},
 "samples": [{"metric": "disk.used_percent", "instance": "/", "value": 82.1, "unit": "%", "detail": "1832 GiB ext4"}],
 "skipped": [{"metric": "smart.failed", "instance": "", "reason": "…"}]}
```

## Report

`~/.local/state/fleet-health/status.json`, replaced atomically on every run:

```json
{"schema": 1, "generated_at": "2026-12-02T19:18:05Z", "stale_after_seconds": 360,
 "hosts": [{"name": "archlinux", "status": "ok|warning|error|offline", "summary": "…",
            "info": {}, "stats": [{"id": "memory", "label": "Memory", "value": "3%", "detail": "…", "fraction": 0.03}],
            "checks": [{"id": "disk", "label": "Disk space", "status": "ok|warning|error|skipped", "value": "82% (/)", "detail": "…"}]}]}
```

A machine that does not answer SSH within 8 seconds is `offline`. A machine
that answers but whose probe fails is `error`, with the reason in `summary`.

## Not built

- Power for machines without a BMC is the sum of CPU and GPU, not wall power.
- No history and no notifications: the bar shows the latest run only.
- This machine (yolanda) is not in the inventory.
