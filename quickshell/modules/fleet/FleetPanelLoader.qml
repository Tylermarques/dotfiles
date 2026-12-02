import QtQuick
import Quickshell
import qs.services

// Creates the machine panel for one screen only while it is open (plus the slide-out).
Scope {
    id: root

    required property ShellScreen modelData
    readonly property bool shown: Panels.fleetScreen === modelData.name

    onShownChanged: if (!shown) hideDelay.restart()

    Timer {
        id: hideDelay
        interval: 320
    }

    LazyLoader {
        active: root.shown || hideDelay.running

        FleetPanel {
            screen: root.modelData
            shown: root.shown
        }
    }
}
