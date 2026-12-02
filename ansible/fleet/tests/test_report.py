import json

import pytest
import yaml

from conftest import FLEET, report

SHA = "abc"
CHECKS = yaml.safe_load((FLEET / "group_vars/all.yml").read_text())["fleet_checks"]


def sample(metric, value, unit="", instance="", detail=""):
    return {"metric": metric, "instance": instance, "value": value, "unit": unit, "detail": detail}


def probe_output(samples, skipped=(), privileged=True, sha=SHA):
    return {"schema": 1, "probe_sha256": sha, "privileged": privileged, "info": {"hostname": "h"},
            "samples": list(samples), "skipped": list(skipped)}


def ran(output):
    return {"rc": 0, "stdout": json.dumps(output) + "\n", "stderr": ""}


def host(result, checks=CHECKS, overrides=None):
    resolved = report.resolve_checks(checks, overrides or {}, "h")
    return report.host_report("h", result, resolved, SHA)


def check(entry, check_id):
    return next(c for c in entry["checks"] if c["id"] == check_id)


HEALTHY = [sample("load.per_core", 0.2), sample("memory.used_percent", 40, "%"),
           sample("disk.used_percent", 50, "%", "/"), sample("systemd.failed_units", 0)]


def test_a_machine_with_every_value_under_its_thresholds_is_ok():
    entry = host(ran(probe_output(HEALTHY)))
    assert entry["status"] == "ok"
    assert entry["summary"] == "All 5 checks pass"


@pytest.mark.parametrize("definition", CHECKS, ids=lambda d: d["id"])
def test_every_defined_check_turns_at_its_own_thresholds(definition):
    item = report.Check.from_mapping(definition)
    floor = item.warn if item.warn is not None else item.error
    assert item.judge(floor - 0.01) is report.Status.OK
    if item.warn is not None:
        assert item.judge(item.warn) is report.Status.WARNING
    if item.error is not None:
        assert item.judge(item.error) is report.Status.ERROR


def test_the_worst_instance_decides_a_check_and_the_worst_check_decides_the_machine():
    samples = HEALTHY + [sample("disk.used_percent", 96, "%", "/home"), sample("disk.used_percent", 88, "%", "/var")]
    entry = host(ran(probe_output(samples)))
    assert entry["status"] == "error"
    disk = check(entry, "disk")
    assert (disk["status"], disk["value"]) == ("error", "96% (/home)")
    assert disk["detail"] == "96% (/home), 88% (/var)"
    assert entry["summary"] == "Disk space: 96% (/home)"


def test_a_metric_the_machine_cannot_report_is_skipped_with_the_probe_reason():
    skipped = [{"metric": "smart.failed", "instance": "", "reason": "needs root"}]
    entry = host(ran(probe_output(HEALTHY, skipped)))
    assert check(entry, "smart") == {"id": "smart", "label": "Disk SMART health", "status": "skipped",
                                     "value": "", "detail": "needs root"}
    assert entry["status"] == "ok"


def test_an_unreachable_machine_is_offline():
    entry = host({"unreachable": True, "msg": "ssh: connect to host h port 22: timed out"})
    assert (entry["status"], entry["checks"]) == ("offline", [])
    assert "timed out" in entry["summary"]


@pytest.mark.parametrize("result, reason", [
    ({"rc": 1, "stdout": "", "stderr": "Traceback: boom"}, "probe exited with 1: Traceback: boom"),
    ({"rc": 0, "stdout": "not json", "stderr": ""}, "probe printed no JSON"),
    ({"rc": 0, "stdout": '{"schema": 99}', "stderr": ""}, "probe output has schema 99, expected 1"),
    (None, "the playbook recorded no probe result"),
])
def test_a_reachable_machine_whose_probe_fails_is_an_error_not_offline(result, reason):
    entry = host(result)
    assert (entry["status"], entry["summary"]) == ("error", reason)


def test_a_probe_without_root_is_a_warning():
    entry = host(ran(probe_output(HEALTHY, privileged=False)))
    assert entry["status"] == "warning"
    assert check(entry, "probe")["value"] == "no root access"


def test_an_installed_probe_that_differs_from_the_repository_is_a_warning():
    entry = host(ran(probe_output(HEALTHY, sha="old")))
    assert check(entry, "probe")["value"] == "out of date"
    assert entry["status"] == "warning"


def test_a_machine_can_override_one_threshold_and_keep_the_rest():
    samples = HEALTHY[:1] + [sample("memory.used_percent", 93, "%")]
    assert check(host(ran(probe_output(samples))), "memory")["status"] == "warning"
    relaxed = host(ran(probe_output(samples)), overrides={"memory": {"warn": 95}})
    assert check(relaxed, "memory")["status"] == "ok"


def test_an_override_for_an_unknown_check_is_refused_and_lists_the_known_ones():
    with pytest.raises(report.ReportError, match="unknown checks \\['memroy'\\].*'memory'"):
        report.resolve_checks(CHECKS, {"memroy": {"warn": 1}}, "h")


@pytest.mark.parametrize("definition, message", [
    ({"id": "x", "label": "X", "metric": "m"}, "set 'warn', 'error' or both"),
    ({"id": "x", "label": "X", "metric": "m", "warn": 9, "error": 5}, "is above 'error'"),
    ({"id": "x", "label": "X", "metric": "m", "warn": 1, "critical": 2}, "unknown keys \\['critical'\\]"),
    ({"id": "x", "metric": "m", "warn": 1}, "missing \\['label'\\]"),
])
def test_a_malformed_check_definition_is_refused_by_name(definition, message):
    with pytest.raises(report.ReportError, match=message):
        report.Check.from_mapping(definition)


def test_power_prefers_the_whole_machine_reading_over_the_parts():
    parts = [sample("power.watts", 45.2, "W", "cpu"), sample("power.watts", 120.4, "W", "gpu0")]
    summed = report.power_stat(report.Samples(parts))
    assert (summed["value"], summed["detail"]) == ("166 W", "cpu 45 W + gpu0 120 W; not the whole machine")
    whole = report.power_stat(report.Samples(parts + [sample("power.watts", 182, "W", "system", "BMC")]))
    assert (whole["value"], whole["detail"]) == ("182 W", "BMC")
    assert report.power_stat(report.Samples([])) is None


def test_stats_show_load_memory_and_uptime_and_leave_out_what_is_absent():
    samples = [sample("load.average", 0.5, "", "1m"), sample("load.average", 1.0, "", "5m"),
               sample("load.average", 1.5, "", "15m"), sample("load.per_core", 0.25), sample("cpu.cores", 4),
               sample("memory.used_bytes", 2**32, "B"), sample("memory.total_bytes", 2**34, "B"),
               sample("uptime.seconds", 93600, "s")]
    stats = {s["id"]: s for s in report.build_stats(report.Samples(samples))}
    assert list(stats) == ["load", "memory", "uptime"]
    assert (stats["load"]["value"], stats["load"]["detail"], stats["load"]["fraction"]) == ("0.50  1.00  1.50", "4 cores", 0.25)
    assert (stats["memory"]["value"], stats["memory"]["detail"]) == ("25%", "4.0 GiB of 16.0 GiB")
    assert stats["uptime"]["value"] == "1d 2h"


def test_the_report_keeps_inventory_order_and_carries_its_freshness():
    hostvars = {"b": {"fleet_probe_result": ran(probe_output(HEALTHY))},
                "a": {"fleet_probe_result": {"unreachable": True, "msg": "down"}}}
    result = report.fleet_report(["b", "a"], hostvars, CHECKS, generated_at="2026-01-01T00:00:00Z",
                                 stale_after_seconds=360, expected_probe_sha256=SHA)
    assert [(h["name"], h["status"]) for h in result["hosts"]] == [("b", "ok"), ("a", "offline")]
    assert (result["schema"], result["generated_at"], result["stale_after_seconds"]) == (1, "2026-01-01T00:00:00Z", 360)
