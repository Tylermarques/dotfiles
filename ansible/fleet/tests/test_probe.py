"""The probe reads a fake /proc and /sys tree; commands are replaced by canned output."""

import json
import os
from types import SimpleNamespace

import pytest

from conftest import probe


def write(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def by_metric(report, metric):
    return {s["instance"]: s for s in report.samples if s["metric"] == metric}


def skip_reasons(report, metric):
    return [s["reason"] for s in report.skipped if s["metric"] == metric]


@pytest.fixture
def report():
    return probe.Report()


@pytest.fixture
def commands(monkeypatch):
    """Canned command output by program name: {"zpool": (exit code, stdout)}."""
    table = {}
    monkeypatch.setattr(probe, "find", lambda program: f"/usr/bin/{program}" if program in table else None)
    monkeypatch.setattr(probe, "run", lambda command: table[command[0]])
    return table


def test_load_per_core_is_the_five_minute_load_divided_by_cores(report, tmp_path, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    write(tmp_path, "proc/loadavg", "1.00 6.00 3.00 2/900 1234\n")
    probe.collect_load(report, tmp_path)
    assert by_metric(report, "load.per_core")[""]["value"] == 1.5
    assert {k: v["value"] for k, v in by_metric(report, "load.average").items()} == {"1m": 1.0, "5m": 6.0, "15m": 3.0}


def test_memory_used_excludes_what_the_kernel_can_reclaim(report, tmp_path):
    write(tmp_path, "proc/meminfo", "MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 750 kB\nSwapTotal: 0 kB\n")
    probe.collect_memory(report, tmp_path)
    assert by_metric(report, "memory.used_percent")[""]["value"] == 25.0
    assert skip_reasons(report, "swap.used_percent") == ["no swap configured"]


def test_memory_used_excludes_the_shrinkable_part_of_the_zfs_arc(report, tmp_path):
    write(tmp_path, "proc/meminfo", "MemTotal: 1000 kB\nMemAvailable: 200 kB\n")
    arc = "10 1 0x01 147 1 2 3\nname type data\nsize 4 614400\nc_min 4 102400\n"
    write(tmp_path, "proc/spl/kstat/zfs/arcstats", arc)
    probe.collect_memory(report, tmp_path)
    # 200 kB available + (600 - 100) kB of ARC = 700 kB, so 30% used.
    assert by_metric(report, "memory.used_percent")[""]["value"] == 30.0


def test_disks_report_local_filesystems_once_per_device(report, tmp_path):
    mounts = (
        "proc /proc proc rw 0 0\n"
        "/dev/sda1 / ext4 rw 0 0\n"
        "/dev/sda1 /snapshots ext4 rw 0 0\n"
        "tank/data /tank zfs rw 0 0\n"
        "nas:/x /mnt/nfs nfs4 rw 0 0\n"
    )
    write(tmp_path, "proc/mounts", mounts)
    stat = SimpleNamespace(f_blocks=1000, f_bfree=250, f_bavail=250, f_frsize=4096)
    probe.collect_disks(report, tmp_path, statvfs=lambda mount: stat)
    assert {k: v["value"] for k, v in by_metric(report, "disk.used_percent").items()} == {"/": 75.0}


def test_cpu_usage_is_the_busy_share_between_two_readings(report, tmp_path):
    write(tmp_path, "proc/stat", "cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 2 3\n")
    before = probe.cpu_ticks(tmp_path)
    write(tmp_path, "proc/stat", "cpu  150 0 150 780 120 0 0 0 0 0\n")
    probe.collect_cpu(report, tmp_path, before, probe.cpu_ticks(tmp_path))
    assert by_metric(report, "cpu.used_percent")[""]["value"] == 50.0


def test_rapl_power_survives_a_counter_wraparound(report):
    before = {"intel-rapl:0": (900_000_000, 1_000_000_000)}
    after = {"intel-rapl:0": (50_000_000, 1_000_000_000)}
    probe.collect_rapl(report, before, after, seconds=0.5)
    assert by_metric(report, "power.watts")["cpu"]["value"] == 300.0


def test_rapl_counts_packages_and_not_their_sub_zones(tmp_path):
    for zone in ("intel-rapl:0", "intel-rapl:1", "intel-rapl:0:0"):
        write(tmp_path, f"sys/class/powercap/{zone}/energy_uj", "5\n")
        write(tmp_path, f"sys/class/powercap/{zone}/max_energy_range_uj", "100\n")
    assert sorted(probe.rapl_energy(tmp_path)) == ["intel-rapl:0", "intel-rapl:1"]


def test_cpu_temperature_is_the_hottest_core_of_each_chip(report, tmp_path):
    write(tmp_path, "sys/class/hwmon/hwmon0/name", "coretemp\n")
    write(tmp_path, "sys/class/hwmon/hwmon0/temp1_input", "41000\n")
    write(tmp_path, "sys/class/hwmon/hwmon0/temp2_input", "57500\n")
    write(tmp_path, "sys/class/hwmon/hwmon1/name", "r8169\n")
    write(tmp_path, "sys/class/hwmon/hwmon1/temp1_input", "99000\n")
    probe.collect_temperatures(report, tmp_path)
    assert {k: v["value"] for k, v in by_metric(report, "temperature.cpu").items()} == {"cpu0": 57.5}


def test_a_machine_without_a_cpu_sensor_says_so(report, tmp_path):
    probe.collect_temperatures(report, tmp_path)
    assert skip_reasons(report, "temperature.cpu") == ["no CPU temperature sensor found"]


def test_nvidia_values_the_card_does_not_report_are_left_out(report, commands):
    commands["nvidia-smi"] = (0, "0, RTX 3070, 37, 2048, 8192, 61, [N/A]\n")
    probe.collect_nvidia(report)
    assert by_metric(report, "gpu.used_percent")["gpu0"]["value"] == 37.0
    assert by_metric(report, "gpu.memory_used_percent")["gpu0"]["value"] == 25.0
    assert by_metric(report, "temperature.gpu")["gpu0"]["value"] == 61.0
    assert by_metric(report, "power.watts") == {}


def test_a_degraded_zpool_is_unhealthy(report, commands):
    commands["zpool"] = (0, "main\t1000\t400\tONLINE\ntank\t1000\t100\tDEGRADED\n")
    probe.collect_zpools(report)
    assert {k: v["value"] for k, v in by_metric(report, "zpool.unhealthy").items()} == {"main": 0, "tank": 1}
    assert by_metric(report, "zpool.used_percent")["main"]["value"] == 40.0


def test_smart_needs_root_and_says_so(report, commands):
    commands["smartctl"] = (0, "{}")
    probe.collect_smart(report, privileged=False)
    assert skip_reasons(report, "smart.failed") == [probe.NEEDS_ROOT]


def test_smart_reports_each_disk_and_skips_a_sleeping_one(report, monkeypatch):
    answers = {
        "--scan": {"devices": [{"name": "/dev/sda", "type": "sat"}, {"name": "/dev/sdb", "type": "scsi"},
                               {"name": "/dev/sdc", "type": "scsi"}]},
        "/dev/sda": {"smart_status": {"passed": True}, "model_name": "EVO", "temperature": {"current": 31}},
        "/dev/sdb": {"smart_status": {"passed": False}, "scsi_model_name": "HUS"},
        "/dev/sdc": {"smartctl": {"exit_status": 2}},
    }
    monkeypatch.setattr(probe, "find", lambda program: "/usr/sbin/smartctl")
    monkeypatch.setattr(probe, "run", lambda command: (0, json.dumps(answers[command[1] if command[1] == "--scan" else command[-1]])))
    probe.collect_smart(report, privileged=True)
    assert {k: v["value"] for k, v in by_metric(report, "smart.failed").items()} == {"sda": 0, "sdb": 1}
    assert by_metric(report, "temperature.disk")["sda"]["value"] == 31
    assert [s["instance"] for s in report.skipped] == ["sdc"]


def test_failed_units_are_counted_and_named(report, commands):
    commands["systemctl"] = (0, "a.service loaded failed failed A\nb.service loaded failed failed B\n")
    probe.collect_systemd(report)
    sample = by_metric(report, "systemd.failed_units")[""]
    assert (sample["value"], sample["detail"]) == (2, "a.service, b.service")


def test_bmc_power_is_the_whole_machine(report, tmp_path, commands):
    write(tmp_path, "dev/ipmi0", "")
    commands["ipmitool"] = (0, "\n    Instantaneous power reading:                   182 Watts\n")
    probe.collect_ipmi_power(report, tmp_path, privileged=True)
    assert by_metric(report, "power.watts")["system"]["value"] == 182


def test_a_broken_collector_costs_only_its_own_metric(report):
    def broken(_report):
        raise ValueError("bad line")

    probe.guarded(report, "load.per_core", broken)
    assert skip_reasons(report, "load.per_core") == ["probe error: ValueError: bad line"]


def test_the_probe_runs_on_this_machine_and_prints_the_documented_shape():
    output = probe.probe()
    assert output["schema"] == probe.SCHEMA
    assert set(output) == {"schema", "probe_sha256", "privileged", "info", "samples", "skipped"}
    assert all(set(s) == {"metric", "instance", "value", "unit", "detail"} for s in output["samples"])
    json.dumps(output)
