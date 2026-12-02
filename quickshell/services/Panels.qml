pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io

// Open/closed state of the shell's overlays. Each holds the name of the screen
// it is shown on ("" = closed); overlays opened by keybind use the focused one.
Singleton {
    id: root

    property string controlCenterScreen: ""
    property string powerMenuScreen: ""
    property string musicLauncherScreen: ""
    property string osdScreen: ""
    property string dashboardScreen: ""
    // Opened by hover it closes when the pointer leaves; opened by IPC/click it
    // stays ("pinned") until toggled again or Esc.
    property bool dashboardPinned: false
    property int dashboardTab: 0
    // Pointer is over the bar's centre (hover hot zone).
    property bool dashboardBarHovered: false

    // Machine panel under the bar's fleet dots. Hover/pin behaves like the dashboard.
    property string fleetScreen: ""
    property string fleetHost: ""
    // Screen name -> x of the centre of that screen's dots, published by FleetDots.
    property var fleetAnchors: ({})
    readonly property real fleetAnchorX: fleetAnchors[fleetScreen] ?? 0
    property bool fleetPinned: false
    property bool fleetBarHovered: false

    readonly property string focusedScreen: Hyprland.focusedMonitor?.name ?? Quickshell.screens[0]?.name ?? ""

    function toggleControlCenter(screenName: string): void {
        controlCenterScreen = controlCenterScreen === screenName ? "" : screenName;
    }
    function closeControlCenter(): void { controlCenterScreen = ""; }

    function togglePowerMenu(): void {
        powerMenuScreen = powerMenuScreen ? "" : focusedScreen;
    }
    function toggleMusicLauncher(): void {
        musicLauncherScreen = musicLauncherScreen ? "" : focusedScreen;
    }

    function openDashboard(screenName: string, pinned: bool): void {
        if (dashboardScreen !== screenName)
            dashboardPinned = false;
        dashboardScreen = screenName;
        dashboardPinned = dashboardPinned || pinned;
    }
    function closeDashboard(): void {
        dashboardScreen = "";
        dashboardPinned = false;
    }
    function toggleDashboard(screenName: string): void {
        if (dashboardScreen === screenName && dashboardPinned)
            closeDashboard();
        else
            openDashboard(screenName, true);
    }

    function setFleetAnchor(screenName: string, x: real): void {
        fleetAnchors = Object.assign({}, fleetAnchors, { [screenName]: x });
    }
    function openFleet(screenName: string, host: string, pinned: bool): void {
        if (fleetScreen !== screenName)
            fleetPinned = false;
        fleetScreen = screenName;
        fleetHost = host;
        fleetPinned = fleetPinned || pinned;
    }
    function closeFleet(): void {
        fleetScreen = "";
        fleetPinned = false;
    }
    function toggleFleet(screenName: string, host: string): void {
        if (fleetScreen === screenName && fleetHost === host && fleetPinned)
            closeFleet();
        else
            openFleet(screenName, host, true);
    }

    // Volume OSD: shown on the focused screen, hidden 3 s after the last call.
    function showOsd(): void {
        osdScreen = focusedScreen;
        osdTimer.restart();
    }

    Timer {
        id: osdTimer
        interval: 3000
        onTriggered: root.osdScreen = ""
    }

    IpcHandler {
        target: "controlcenter"

        function toggle(): void { root.toggleControlCenter(root.focusedScreen); }
        function close(): void { root.closeControlCenter(); }
    }

    IpcHandler {
        target: "dashboard"

        function toggle(): void { root.toggleDashboard(root.focusedScreen); }
        function close(): void { root.closeDashboard(); }
        // 0 = Dashboard, 1 = Media, 2 = Performance
        function tab(index: int): void {
            root.dashboardTab = index;
            root.openDashboard(root.focusedScreen, true);
        }
    }

    IpcHandler {
        target: "fleet"

        // host is a machine name from ansible/fleet/inventory.yml.
        function toggle(host: string): void { root.toggleFleet(root.focusedScreen, host); }
        function close(): void { root.closeFleet(); }
    }

    IpcHandler {
        target: "power"

        function toggle(): void { root.togglePowerMenu(); }
        function close(): void { root.powerMenuScreen = ""; }
    }

    IpcHandler {
        target: "music"

        function toggle(): void { root.toggleMusicLauncher(); }
        function close(): void { root.musicLauncherScreen = ""; }
    }

    IpcHandler {
        target: "osd"

        // Not "show": that collides with the `qs ipc show` subcommand.
        function popup(): void { root.showOsd(); }
    }
}
