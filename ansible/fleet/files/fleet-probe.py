#!/usr/bin/env python3
"""Read one machine's health and print it as JSON on stdout.

The probe reports measurements only. It does not decide what is healthy: the
checks and their thresholds live on the controller (group_vars/all.yml).

Standard library only, Python 3.9+, takes no arguments and reads no
environment, because setup.yml installs a root-owned copy that sudo runs.
The output format is described in ../README.md.
"""

import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCHEMA = 1
SAMPLE_SECONDS = 0.5
COMMAND_TIMEOUT_SECONDS = 15
COMMAND_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# Filesystems that hold local data. ZFS is reported per pool, not per mount.
DISK_FILESYSTEMS = frozenset(
    {"ext2", "ext3", "ext4", "xfs", "btrfs", "vfat", "exfat", "f2fs", "ntfs", "ntfs3", "bcachefs"}
)
CPU_SENSOR_CHIPS = frozenset({"coretemp", "k10temp", "zenpower", "cpu_thermal"})
NEEDS_ROOT = "needs root: run setup.yml to install the probe with sudo access"


class Report:
    """Collects samples, and the metrics that could not be read with the reason."""

    def __init__(self):
        self.samples = []
        self.skipped = []

    def add(self, metric, value, unit="", instance="", detail=""):
        self.samples.append(
            {"metric": metric, "instance": instance, "value": value, "unit": unit, "detail": detail}
        )

    def skip(self, metric, reason, instance=""):
        self.skipped.append({"metric": metric, "instance": instance, "reason": reason})


def run(command):
    """Run a command with a fixed PATH. Return (exit code, stdout)."""
    done = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=COMMAND_TIMEOUT_SECONDS,
        env={"PATH": COMMAND_PATH, "LC_ALL": "C"},
        text=True,
        check=False,
    )
    return done.returncode, done.stdout


def find(program):
    return shutil.which(program, path=COMMAND_PATH)


def read(path):
    return Path(path).read_text().strip()


def key_values(text):
    """Parse 'Key:   123 kB' lines (as in /proc/meminfo) into {key: int}."""
    values = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        fields = rest.split()
        if fields and fields[0].isdigit():
            values[key.strip()] = int(fields[0])
    return values


# --- counters that need two readings ---------------------------------------


def cpu_ticks(root):
    """Return (busy, total) jiffies from the first line of /proc/stat."""
    fields = [int(x) for x in read(root / "proc/stat").splitlines()[0].split()[1:]]
    idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
    return sum(fields) - idle, sum(fields)


def rapl_zones(root):
    """Top-level RAPL zones (one per CPU package), not their sub-zones."""
    base = root / "sys/class/powercap"
    if not base.is_dir():
        return []
    return sorted(p for p in base.iterdir() if re.fullmatch(r"intel-rapl:\d+", p.name))


def rapl_energy(root):
    """Return {zone name: (energy in uJ, counter range in uJ)}."""
    return {
        zone.name: (int(read(zone / "energy_uj")), int(read(zone / "max_energy_range_uj")))
        for zone in rapl_zones(root)
    }


def collect_cpu(report, root, before, after):
    busy = after[0] - before[0]
    total = after[1] - before[1]
    if total > 0:
        report.add("cpu.used_percent", round(100 * busy / total, 1), "%")


def collect_rapl(report, before, after, seconds):
    if not before:
        report.skip("power.watts", "no RAPL power counters", "cpu")
        return
    joules = 0.0
    for zone, (start, span) in before.items():
        end = after[zone][0]
        joules += ((end - start) % span) / 1e6
    report.add("power.watts", round(joules / seconds, 1), "W", "cpu", "CPU packages (RAPL)")


# --- single readings --------------------------------------------------------


def collect_load(report, root):
    one, five, fifteen = (float(x) for x in read(root / "proc/loadavg").split()[:3])
    cores = os.cpu_count() or 1
    for name, value in (("1m", one), ("5m", five), ("15m", fifteen)):
        report.add("load.average", value, "", name)
    report.add("load.per_core", round(five / cores, 2), "", "", f"5 min load {five} on {cores} cores")
    report.add("cpu.cores", cores)


def collect_memory(report, root):
    mem = key_values(read(root / "proc/meminfo"))
    total = mem["MemTotal"] * 1024
    available = mem["MemAvailable"] * 1024
    # The kernel does not count the ZFS ARC as available, but ZFS shrinks it
    # to c_min under memory pressure.
    arcstats = root / "proc/spl/kstat/zfs/arcstats"
    if arcstats.exists():
        arc = {f[0]: int(f[2]) for f in (line.split() for line in read(arcstats).splitlines()[2:]) if len(f) == 3}
        available = min(total, available + max(0, arc["size"] - arc["c_min"]))
    used = total - available
    report.add("memory.total_bytes", total, "B")
    report.add("memory.used_bytes", used, "B")
    report.add("memory.used_percent", round(100 * used / total, 1), "%")
    swap_total = mem.get("SwapTotal", 0) * 1024
    if swap_total:
        swap_used = swap_total - mem.get("SwapFree", 0) * 1024
        report.add("swap.total_bytes", swap_total, "B")
        report.add("swap.used_bytes", swap_used, "B")
        report.add("swap.used_percent", round(100 * swap_used / swap_total, 1), "%")
    else:
        report.skip("swap.used_percent", "no swap configured")


def collect_disks(report, root, statvfs=os.statvfs):
    seen = set()
    for line in read(root / "proc/mounts").splitlines():
        device, mount, fstype = line.split()[:3]
        if fstype not in DISK_FILESYSTEMS or device in seen:
            continue
        seen.add(device)
        mount = mount.replace("\\040", " ")
        stat = statvfs(mount)
        used = stat.f_blocks - stat.f_bfree
        usable = used + stat.f_bavail
        if usable <= 0:
            continue
        size = stat.f_blocks * stat.f_frsize
        report.add("disk.used_percent", round(100 * used / usable, 1), "%", mount, f"{size / 2**30:.0f} GiB {fstype}")
    if not seen:
        report.skip("disk.used_percent", "no local filesystems mounted")


def collect_zpools(report):
    if not find("zpool"):
        report.skip("zpool.unhealthy", "no ZFS on this machine")
        report.skip("zpool.used_percent", "no ZFS on this machine")
        return
    code, out = run(["zpool", "list", "-Hp", "-o", "name,size,alloc,health"])
    if code != 0:
        report.skip("zpool.unhealthy", f"zpool list exited with {code}")
        report.skip("zpool.used_percent", f"zpool list exited with {code}")
        return
    for line in out.splitlines():
        name, size, alloc, health = line.split("\t")
        report.add("zpool.unhealthy", 0 if health == "ONLINE" else 1, "", name, health)
        report.add(
            "zpool.used_percent", round(100 * int(alloc) / int(size), 1), "%", name, f"{int(size) / 2**40:.1f} TiB"
        )


def collect_temperatures(report, root):
    cpu_chips = 0
    hwmon = root / "sys/class/hwmon"
    for chip in sorted(hwmon.iterdir()) if hwmon.is_dir() else []:
        name = read(chip / "name")
        readings = [int(read(p)) / 1000 for p in chip.glob("temp*_input")]
        if not readings:
            continue
        if name in CPU_SENSOR_CHIPS:
            report.add("temperature.cpu", round(max(readings), 1), "°C", f"cpu{cpu_chips}", name)
            cpu_chips += 1
        elif name == "nvme":
            device = os.path.basename(os.path.realpath(chip / "device"))
            report.add("temperature.disk", round(int(read(chip / "temp1_input")) / 1000, 1), "°C", device)
    if cpu_chips:
        return
    zones = [int(read(p)) / 1000 for p in (root / "sys/class/thermal").glob("thermal_zone*/temp")]
    if zones:
        report.add("temperature.cpu", round(max(zones), 1), "°C", "cpu0", "thermal zone")
    else:
        report.skip("temperature.cpu", "no CPU temperature sensor found")


def collect_nvidia(report):
    metrics = ("gpu.used_percent", "gpu.memory_used_percent", "temperature.gpu")
    if not find("nvidia-smi"):
        for metric in metrics:
            report.skip(metric, "no NVIDIA GPU tools on this machine")
        return
    query = "index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw"
    code, out = run(["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"])
    if code != 0:
        for metric in metrics:
            report.skip(metric, f"nvidia-smi exited with {code}")
        return

    def number(text):
        try:
            return float(text)
        except ValueError:  # "[N/A]" for a value the card does not report
            return None

    for line in out.splitlines():
        index, name, used, mem_used, mem_total, temp, power = (f.strip() for f in line.split(","))
        gpu = f"gpu{index}"
        used, mem_used, mem_total, temp, power = (number(x) for x in (used, mem_used, mem_total, temp, power))
        if used is not None:
            report.add("gpu.used_percent", used, "%", gpu, name)
        if mem_used is not None and mem_total:
            detail = f"{mem_used / 1024:.1f} of {mem_total / 1024:.1f} GiB"
            report.add("gpu.memory_used_percent", round(100 * mem_used / mem_total, 1), "%", gpu, detail)
        if temp is not None:
            report.add("temperature.gpu", temp, "°C", gpu, name)
        if power is not None:
            report.add("power.watts", round(power, 1), "W", gpu, name)


def collect_ipmi_power(report, root, privileged):
    """Whole-machine power from the BMC, on servers that have one."""
    if not (root / "dev/ipmi0").exists() or not find("ipmitool"):
        report.skip("power.watts", "no BMC (IPMI) on this machine", "system")
        return
    if not privileged:
        report.skip("power.watts", NEEDS_ROOT, "system")
        return
    code, out = run(["ipmitool", "dcmi", "power", "reading"])
    match = re.search(r"Instantaneous power reading:\s+(\d+)\s+Watts", out)
    if code != 0 or not match:
        report.skip("power.watts", "the BMC gave no power reading", "system")
        return
    report.add("power.watts", int(match.group(1)), "W", "system", "whole machine (BMC)")


def collect_battery(report, root):
    for supply in sorted((root / "sys/class/power_supply").glob("BAT*")):
        power = supply / "power_now"
        if power.exists() and read(supply / "status") == "Discharging":
            report.add("power.watts", round(int(read(power)) / 1e6, 1), "W", "system", "battery discharge rate")


def smart_one(device):
    """Return (name, parsed smartctl JSON or None). Never wakes a sleeping disk."""
    _code, out = run(["smartctl", "-H", "-A", "-n", "standby", "-j", "-d", device["type"], device["name"]])
    try:
        return device["name"], json.loads(out)
    except ValueError:
        return device["name"], None


def collect_smart(report, privileged):
    if not find("smartctl"):
        report.skip("smart.failed", "smartctl is not installed (package smartmontools)")
        return
    if not privileged:
        report.skip("smart.failed", NEEDS_ROOT)
        return
    code, out = run(["smartctl", "--scan", "-j"])
    devices = json.loads(out).get("devices", []) if code == 0 else []
    if not devices:
        report.skip("smart.failed", "smartctl found no disks")
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(smart_one, devices))
    for path, data in results:
        name = os.path.basename(path)
        status = (data or {}).get("smart_status")
        if status is None:
            report.skip("smart.failed", "no SMART status (asleep or unsupported)", name)
            continue
        model = data.get("model_name") or data.get("scsi_model_name") or ""
        report.add("smart.failed", 0 if status["passed"] else 1, "", name, model)
        temp = data.get("temperature", {}).get("current")
        # NVMe temperatures already come from hwmon.
        if temp is not None and not name.startswith("nvme"):
            report.add("temperature.disk", temp, "°C", name, model)


def collect_systemd(report):
    if not find("systemctl"):
        report.skip("systemd.failed_units", "no systemd on this machine")
        return
    code, out = run(["systemctl", "list-units", "--failed", "--no-legend", "--plain", "--no-pager"])
    if code != 0:
        report.skip("systemd.failed_units", f"systemctl exited with {code}")
        return
    units = [line.split()[0] for line in out.splitlines() if line.strip()]
    report.add("systemd.failed_units", len(units), "", "", ", ".join(units))


def collect_edac(report, root):
    controllers = sorted((root / "sys/devices/system/edac/mc").glob("mc[0-9]*"))
    if not controllers:
        for metric in ("memory.corrected_errors", "memory.uncorrected_errors"):
            report.skip(metric, "no ECC error reporting (EDAC) on this machine")
        return
    report.add("memory.corrected_errors", sum(int(read(c / "ce_count")) for c in controllers))
    report.add("memory.uncorrected_errors", sum(int(read(c / "ue_count")) for c in controllers))


def collect_uptime(report, root):
    report.add("uptime.seconds", int(float(read(root / "proc/uptime").split()[0])), "s")


def machine_info(root):
    os_name = ""
    for line in read(root / "etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            os_name = line.split("=", 1)[1].strip('"')
    cpu = ""
    for line in read(root / "proc/cpuinfo").splitlines():
        if line.startswith("model name"):
            cpu = line.split(":", 1)[1].strip()
            break
    return {"hostname": socket.gethostname(), "os": os_name, "kernel": platform.release(), "cpu": cpu}


def guarded(report, metric, collector, *args):
    """A broken collector costs its own metric, with the reason, not the report."""
    try:
        collector(report, *args)
    except Exception as error:  # noqa: BLE001 - reported in the output, per metric
        report.skip(metric, f"probe error: {type(error).__name__}: {error}")


def probe(root=Path("/")):
    report = Report()
    privileged = os.geteuid() == 0

    try:
        rapl_before = rapl_energy(root)
        rapl_error = None
    except PermissionError:
        rapl_before, rapl_error = None, NEEDS_ROOT
    cpu_before = cpu_ticks(root)
    started = time.monotonic()

    # The slow readings run inside the sampling window of the counters.
    guarded(report, "smart.failed", collect_smart, privileged)
    guarded(report, "power.watts", collect_ipmi_power, root, privileged)
    guarded(report, "gpu.used_percent", collect_nvidia)
    guarded(report, "zpool.unhealthy", collect_zpools)
    guarded(report, "systemd.failed_units", collect_systemd)
    guarded(report, "load.per_core", collect_load, root)
    guarded(report, "memory.used_percent", collect_memory, root)
    guarded(report, "disk.used_percent", collect_disks, root)
    guarded(report, "temperature.cpu", collect_temperatures, root)
    guarded(report, "power.watts", collect_battery, root)
    guarded(report, "memory.uncorrected_errors", collect_edac, root)
    guarded(report, "uptime.seconds", collect_uptime, root)

    time.sleep(max(0.0, SAMPLE_SECONDS - (time.monotonic() - started)))
    seconds = time.monotonic() - started
    guarded(report, "cpu.used_percent", collect_cpu, root, cpu_before, cpu_ticks(root))
    if rapl_error:
        report.skip("power.watts", rapl_error, "cpu")
    else:
        guarded(report, "power.watts", lambda r: collect_rapl(r, rapl_before, rapl_energy(root), seconds))

    return {
        "schema": SCHEMA,
        "probe_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "privileged": privileged,
        "info": machine_info(root),
        "samples": report.samples,
        "skipped": report.skipped,
    }


if __name__ == "__main__":
    json.dump(probe(), sys.stdout)
    sys.stdout.write("\n")
