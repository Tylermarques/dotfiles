"""Turn the probe output of every machine into the status report the bar reads.

The checks (which metric, which thresholds) come from group_vars/all.yml. This
module applies them and formats values for display, so the bar only draws.
The report format is described in ../README.md.
"""

import json
from dataclasses import dataclass
from enum import Enum

REPORT_SCHEMA = 1
PROBE_SCHEMA = 1


class ReportError(Exception):
    """The check definitions are wrong. The message names the entry to fix."""


class Status(Enum):
    """A check or machine state. Higher rank wins when states are combined."""

    SKIPPED = ("skipped", 0)
    OK = ("ok", 1)
    WARNING = ("warning", 2)
    ERROR = ("error", 3)
    OFFLINE = ("offline", 4)

    def __init__(self, label, rank):
        self.label = label
        self.rank = rank

    @classmethod
    def worst(cls, statuses):
        return max(statuses, key=lambda s: s.rank, default=cls.SKIPPED)


@dataclass(frozen=True)
class Check:
    """One test: a metric and the values at which it becomes a warning or an error."""

    id: str
    label: str
    metric: str
    warn: float = None
    error: float = None

    FIELDS = ("id", "label", "metric", "warn", "error")

    @classmethod
    def from_mapping(cls, raw, override=None):
        merged = {**raw, **(override or {})}
        unknown = sorted(set(merged) - set(cls.FIELDS))
        if unknown:
            raise ReportError(f"check {merged.get('id', '?')!r}: unknown keys {unknown}; known keys are {cls.FIELDS}")
        missing = [key for key in ("id", "label", "metric") if not merged.get(key)]
        if missing:
            raise ReportError(f"check {merged.get('id', '?')!r}: missing {missing}")
        check = cls(**merged)
        if check.warn is None and check.error is None:
            raise ReportError(f"check {check.id!r}: set 'warn', 'error' or both")
        if check.warn is not None and check.error is not None and check.warn > check.error:
            raise ReportError(f"check {check.id!r}: 'warn' ({check.warn}) is above 'error' ({check.error})")
        return check

    def judge(self, value):
        if self.error is not None and value >= self.error:
            return Status.ERROR
        if self.warn is not None and value >= self.warn:
            return Status.WARNING
        return Status.OK

    def evaluate(self, probe):
        samples = [s for s in probe["samples"] if s["metric"] == self.metric]
        if not samples:
            reasons = [s["reason"] for s in probe["skipped"] if s["metric"] == self.metric]
            reason = reasons[0] if reasons else f"the probe did not report {self.metric}"
            return self.result(Status.SKIPPED, "", reason)
        judged = [(self.judge(s["value"]), s) for s in samples]
        status = Status.worst(j[0] for j in judged)
        # Show the highest value among the samples in the worst state.
        worst = max((s for st, s in judged if st is status), key=lambda s: s["value"])
        bad = [s for st, s in judged if st is not Status.OK]
        if len(bad) > 1:
            detail = ", ".join(format_sample(s) for s in sorted(bad, key=lambda s: -s["value"]))
        else:
            detail = worst["detail"]
        return self.result(status, format_sample(worst), detail)

    def result(self, status, value, detail):
        return {"id": self.id, "label": self.label, "status": status.label, "value": value, "detail": detail}


def resolve_checks(definitions, overrides, host):
    """Apply one machine's threshold overrides (host_vars) to the shared checks."""
    known = [d.get("id") for d in definitions]
    stray = sorted(set(overrides) - set(known))
    if stray:
        raise ReportError(f"{host}: fleet_check_overrides names unknown checks {stray}; known checks are {known}")
    return [Check.from_mapping(d, overrides.get(d["id"])) for d in definitions]


# --- formatting ---------------------------------------------------------------


def format_number(value, unit):
    if unit == "%":
        return f"{value:.0f}%"
    if unit == "°C":
        return f"{value:.0f} °C"
    if unit == "W":
        return f"{value:.0f} W"
    return f"{value:g}"


def format_sample(sample):
    text = format_number(sample["value"], sample["unit"])
    return f"{text} ({sample['instance']})" if sample["instance"] else text


def format_bytes(count):
    return f"{count / 2**30:.1f} GiB"


def format_duration(seconds):
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {rest // 60}m"


class Samples:
    """Lookup over one probe's samples."""

    def __init__(self, samples):
        self._samples = samples

    def all(self, metric):
        return [s for s in self._samples if s["metric"] == metric]

    def value(self, metric, instance=""):
        for sample in self._samples:
            if sample["metric"] == metric and sample["instance"] == instance:
                return sample["value"]
        return None


def power_stat(samples):
    """Whole-machine watts when the machine reports them, else the sum of the parts."""
    readings = samples.all("power.watts")
    if not readings:
        return None
    system = [r for r in readings if r["instance"] == "system"]
    if system:
        return {"id": "power", "label": "Power", "value": f"{system[0]['value']:.0f} W", "detail": system[0]["detail"]}
    total = sum(r["value"] for r in readings)
    parts = " + ".join(f"{r['instance']} {r['value']:.0f} W" for r in readings)
    return {"id": "power", "label": "Power", "value": f"{total:.0f} W", "detail": f"{parts}; not the whole machine"}


def build_stats(samples):
    """The current readings the menu shows, in display order. Absent ones are left out."""
    stats = []

    def add(stat_id, label, value, detail="", fraction=None):
        stat = {"id": stat_id, "label": label, "value": value, "detail": detail}
        if fraction is not None:
            stat["fraction"] = round(min(1.0, max(0.0, fraction)), 3)
        stats.append(stat)

    load = [samples.value("load.average", name) for name in ("1m", "5m", "15m")]
    cores = samples.value("cpu.cores")
    if None not in load:
        per_core = samples.value("load.per_core")
        add("load", "Load", "  ".join(f"{v:.2f}" for v in load), f"{cores:g} cores" if cores else "", per_core)
    cpu = samples.value("cpu.used_percent")
    if cpu is not None:
        add("cpu", "CPU", f"{cpu:.0f}%", fraction=cpu / 100)
    used, total = samples.value("memory.used_bytes"), samples.value("memory.total_bytes")
    if used is not None and total:
        add("memory", "Memory", f"{100 * used / total:.0f}%", f"{format_bytes(used)} of {format_bytes(total)}", used / total)
    used, total = samples.value("swap.used_bytes"), samples.value("swap.total_bytes")
    if used is not None and total:
        add("swap", "Swap", f"{100 * used / total:.0f}%", f"{format_bytes(used)} of {format_bytes(total)}", used / total)
    for gpu in samples.all("gpu.used_percent"):
        memory = [m for m in samples.all("gpu.memory_used_percent") if m["instance"] == gpu["instance"]]
        detail = f"VRAM {memory[0]['detail']}" if memory else gpu["detail"]
        add(gpu["instance"], "GPU", f"{gpu['value']:.0f}%", detail, gpu["value"] / 100)
    power = power_stat(samples)
    if power:
        stats.append(power)
    temperatures = []
    for metric, name in (("temperature.cpu", "CPU"), ("temperature.gpu", "GPU"), ("temperature.disk", "disk")):
        readings = samples.all(metric)
        if readings:
            temperatures.append(f"{name} {max(r['value'] for r in readings):.0f}°")
    if temperatures:
        add("temperature", "Temp", "  ".join(temperatures), "°C, hottest sensor of each kind")
    volumes = samples.all("disk.used_percent") + samples.all("zpool.used_percent")
    if volumes:
        fullest = max(volumes, key=lambda s: s["value"])
        add("storage", "Storage", format_sample(fullest), f"fullest of {len(volumes)} volumes", fullest["value"] / 100)
    uptime = samples.value("uptime.seconds")
    if uptime is not None:
        add("uptime", "Uptime", format_duration(uptime))
    return stats


# --- per machine ----------------------------------------------------------------


def probe_check(probe, expected_sha256):
    """Is the probe the current one, and does it run as root?"""
    result = {"id": "probe", "label": "Probe", "value": "", "detail": ""}
    if not probe["privileged"]:
        return {**result, "status": Status.WARNING.label, "value": "no root access",
                "detail": "root-only checks are skipped; run setup.yml"}
    if probe["probe_sha256"] != expected_sha256:
        return {**result, "status": Status.WARNING.label, "value": "out of date",
                "detail": "the installed probe differs from the repository copy; run setup.yml"}
    return {**result, "status": Status.OK.label, "value": "current"}


def parse_probe(result):
    """Return (probe output, None) or (None, why the probe result is unusable)."""
    if result.get("rc") != 0:
        text = (result.get("stderr") or result.get("stdout") or result.get("msg") or "").strip()
        return None, f"probe exited with {result.get('rc')}: {text[-300:]}"
    lines = [line for line in (result.get("stdout") or "").splitlines() if line.strip()]
    try:
        probe = json.loads(lines[-1])
    except (IndexError, ValueError):
        return None, "probe printed no JSON"
    if not isinstance(probe, dict) or probe.get("schema") != PROBE_SCHEMA:
        return None, f"probe output has schema {probe.get('schema') if isinstance(probe, dict) else '?'}, expected {PROBE_SCHEMA}"
    return probe, None


def host_report(name, result, checks, expected_sha256):
    entry = {"name": name, "summary": "", "info": {}, "stats": [], "checks": []}
    if result is None:
        return {**entry, "status": Status.ERROR.label, "summary": "the playbook recorded no probe result"}
    if result.get("unreachable"):
        return {**entry, "status": Status.OFFLINE.label, "summary": str(result.get("msg", "unreachable"))[-300:]}
    probe, problem = parse_probe(result)
    if problem:
        return {**entry, "status": Status.ERROR.label, "summary": problem}

    results = [check.evaluate(probe) for check in checks] + [probe_check(probe, expected_sha256)]
    by_label = {s.label: s for s in Status}
    status = Status.worst(by_label[r["status"]] for r in results)
    failing = [r for r in results if r["status"] in (Status.WARNING.label, Status.ERROR.label)]
    ran = [r for r in results if r["status"] != Status.SKIPPED.label]
    if status is Status.SKIPPED:
        status, summary = Status.ERROR, "no check could run"
    elif failing:
        summary = "; ".join(f"{r['label']}: {r['value']}" for r in failing)
    else:
        summary = f"All {len(ran)} checks pass"
    return {
        **entry,
        "status": status.label,
        "summary": summary,
        "info": probe["info"],
        "stats": build_stats(Samples(probe["samples"])),
        "checks": results,
    }


def fleet_report(hosts, hostvars, checks, generated_at, stale_after_seconds, expected_probe_sha256):
    """Build the whole report. `hosts` is the ordered list of machine names."""
    entries = []
    for name in hosts:
        host = hostvars[name]
        resolved = resolve_checks(checks, host.get("fleet_check_overrides") or {}, name)
        entries.append(host_report(name, host.get("fleet_probe_result"), resolved, expected_probe_sha256))
    return {
        "schema": REPORT_SCHEMA,
        "generated_at": generated_at,
        "stale_after_seconds": stale_after_seconds,
        "hosts": entries,
    }


class FilterModule:
    def filters(self):
        return {"fleet_report": self._fleet_report}

    @staticmethod
    def _fleet_report(*args, **kwargs):
        from ansible.errors import AnsibleFilterError

        try:
            return fleet_report(*args, **kwargs)
        except ReportError as error:
            raise AnsibleFilterError(str(error)) from error
