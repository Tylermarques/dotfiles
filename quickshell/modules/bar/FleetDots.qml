import QtQuick
import qs.components
import qs.services
import qs.theme

// One dot per machine, coloured by its health. Hovering a dot drops down that
// machine's panel; clicking pins the panel open or closes it.
Rectangle {
    id: root

    required property string screenName
    readonly property int pitch: 22
    readonly property int hoveredIndex: mouse.containsMouse
        ? Math.max(0, Math.min(Fleet.hosts.length - 1, Math.floor((mouse.mouseX - dots.x) / pitch)))
        : -1
    readonly property string hoveredHost: Fleet.hosts[hoveredIndex]?.name ?? ""

    visible: Fleet.hosts.length > 0
    implicitWidth: dots.width + 20
    implicitHeight: 32
    radius: Theme.radius
    color: Theme.surface

    // Centre of the dots in the bar window. Reading x and parent.x makes the
    // binding follow layout changes (the tray growing, for example).
    readonly property real centreX: {
        x; parent.x; width;
        return mapToItem(null, width / 2, 0).x;
    }
    onCentreXChanged: Panels.setFleetAnchor(screenName, centreX)

    onHoveredHostChanged: {
        Panels.fleetBarHovered = hoveredHost !== "";
        if (hoveredHost === "")
            openDelay.stop();
        else if (Panels.fleetScreen === screenName)
            Panels.openFleet(screenName, hoveredHost, false);
        else
            openDelay.restart();
    }

    Timer {
        id: openDelay
        interval: 200
        onTriggered: if (root.hoveredHost !== "") Panels.openFleet(root.screenName, root.hoveredHost, false)
    }

    Row {
        id: dots
        anchors.centerIn: parent

        Repeater {
            model: Fleet.hosts

            Item {
                id: slot
                required property var modelData
                required property int index
                readonly property string status: Fleet.hostStatus(modelData)
                readonly property bool current: Panels.fleetScreen === root.screenName && Panels.fleetHost === modelData.name

                width: root.pitch
                height: 32

                Rectangle {
                    anchors.centerIn: parent
                    width: slot.current || root.hoveredIndex === slot.index ? 16 : 12
                    height: width
                    radius: width / 2
                    // Hollow when the report is stale: the last known colour would be a guess.
                    color: slot.status === "unknown" ? "transparent" : Fleet.statusInfo(slot.status).color
                    border.width: slot.status === "unknown" ? 2 : 0
                    border.color: Fleet.statusInfo(slot.status).color

                    Behavior on width {
                        NumberAnimation { duration: 120 }
                    }
                    Behavior on color {
                        ColorAnimation { duration: 300 }
                    }
                }
            }
        }
    }

    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: {
            openDelay.stop();
            if (root.hoveredHost !== "")
                Panels.toggleFleet(root.screenName, root.hoveredHost);
        }
    }
}
