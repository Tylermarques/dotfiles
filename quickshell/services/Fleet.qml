pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import qs.config
import qs.theme

// Health of each machine, from the report that ~/dotfiles/ansible/fleet writes
// (health.yml on fleet-health.timer; format in that directory's README.md).
// This only reads the file and watches it for changes.
Singleton {
    id: root

    property var hosts: []
    property string generatedAt: ""
    property int staleAfterSeconds: 0

    readonly property real ageSeconds: generatedAt ? (Time.now.getTime() - new Date(generatedAt).getTime()) / 1000 : Infinity
    // The timer stopped or the playbook fails: what the report says is no longer known to be true.
    readonly property bool stale: ageSeconds > staleAfterSeconds
    readonly property string ageText: {
        if (!generatedAt) return "no report yet";
        const minutes = Math.floor(ageSeconds / 60);
        if (minutes < 1) return "updated just now";
        if (minutes < 60) return `updated ${minutes} min ago`;
        return `updated ${Math.floor(minutes / 60)} h ago`;
    }

    // Report status -> label and colour, for machines and for single checks.
    readonly property var statuses: ({
        ok: { label: "Healthy", color: Theme.statusOk },
        warning: { label: "Warning", color: Theme.statusWarning },
        error: { label: "Error", color: Theme.statusError },
        offline: { label: "Offline", color: Theme.statusOffline },
        skipped: { label: "Not available", color: Theme.statusOffline },
        unknown: { label: "Unknown", color: Theme.statusOffline }
    })

    function statusInfo(status: string): var {
        return statuses[status] ?? statuses.unknown;
    }

    // A stale report says nothing certain about a machine.
    function hostStatus(host: var): string {
        return stale ? "unknown" : host.status;
    }

    function host(name: string): var {
        return hosts.find(h => h.name === name) ?? null;
    }

    // Fallback in case a change notification is missed.
    Timer {
        interval: 300000
        repeat: true
        running: true
        onTriggered: file.reload()
    }

    FileView {
        id: file
        path: Config.expand(Config.fleet.file)
        watchChanges: true
        // Ansible replaces the file atomically (rename), so reload on any change.
        onFileChanged: reload()
        onLoaded: {
            try {
                const report = JSON.parse(text());
                root.hosts = report.hosts ?? [];
                root.generatedAt = report.generated_at ?? "";
                root.staleAfterSeconds = report.stale_after_seconds ?? 0;
            } catch (e) {
                console.warn("Fleet: cannot parse", path, e);
            }
        }
        onLoadFailed: console.warn("Fleet: cannot read", path, "- run setup.yml in ~/dotfiles/ansible/fleet")
    }
}
