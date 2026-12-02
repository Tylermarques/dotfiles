import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland
import qs.components
import qs.services
import qs.theme

// Drop-down under the bar's machine dots: current readings on the left, the
// result of every check on the right. Only the card takes input.
PanelWindow {
    id: root

    required property bool shown
    property bool slidIn: false
    // Keeps the last machine while the card slides out.
    property var host: null
    readonly property var liveHost: Fleet.host(Panels.fleetHost)
    readonly property string status: host ? Fleet.hostStatus(host) : "unknown"
    readonly property var statusInfo: Fleet.statusInfo(status)

    onLiveHostChanged: if (liveHost) host = liveHost
    Component.onCompleted: {
        host = liveHost;
        Qt.callLater(() => slidIn = true);
    }

    anchors {
        top: true
        left: true
        right: true
    }
    implicitHeight: card.implicitHeight + 24
    color: "transparent"
    exclusionMode: ExclusionMode.Normal
    exclusiveZone: 0
    mask: Region { item: card }
    WlrLayershell.namespace: "quickshell:fleet"
    WlrLayershell.layer: WlrLayer.Top
    WlrLayershell.keyboardFocus: shown && Panels.fleetPinned ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None

    // Hover-opened: close shortly after the pointer leaves both card and dots.
    readonly property bool keepOpen: Panels.fleetPinned || cardHover.hovered || Panels.fleetBarHovered
    onKeepOpenChanged: keepOpen ? closeTimer.stop() : closeTimer.restart()
    Timer {
        id: closeTimer
        interval: 300
        onTriggered: if (!root.keepOpen) Panels.closeFleet()
    }

    Rectangle {
        id: card

        x: Math.max(8, Math.min(parent.width - width - 8, Panels.fleetAnchorX - width / 2))
        y: root.shown && root.slidIn ? 0 : -height - 8
        opacity: root.shown && root.slidIn ? 1 : 0
        implicitWidth: content.implicitWidth + 40
        implicitHeight: content.implicitHeight + 36
        // Square top edge so it reads as hanging off the bar.
        topLeftRadius: 0
        topRightRadius: 0
        bottomLeftRadius: 24
        bottomRightRadius: 24
        color: Theme.surface
        border.width: 1
        border.color: Theme.alpha(Theme.outline, 0.2)
        clip: true

        Behavior on y {
            NumberAnimation { duration: 300; easing.type: Easing.OutCubic }
        }
        Behavior on opacity {
            NumberAnimation { duration: 200 }
        }
        Behavior on implicitHeight {
            NumberAnimation { duration: 200; easing.type: Easing.OutCubic }
        }

        HoverHandler {
            id: cardHover
        }

        Item {
            anchors.fill: parent
            focus: true
            Keys.onEscapePressed: Panels.closeFleet()
        }

        ColumnLayout {
            id: content
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.topMargin: 18
            anchors.leftMargin: 20
            spacing: 14

            // Machine name, state and one-line summary.
            RowLayout {
                Layout.fillWidth: true
                spacing: 12

                Rectangle {
                    implicitWidth: 16
                    implicitHeight: 16
                    radius: 8
                    color: root.status === "unknown" ? "transparent" : root.statusInfo.color
                    border.width: root.status === "unknown" ? 2 : 0
                    border.color: root.statusInfo.color
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0
                    RowLayout {
                        spacing: 10
                        StyledText {
                            text: root.host?.name ?? ""
                            font.pixelSize: 19
                            font.bold: true
                        }
                        StyledText {
                            text: root.statusInfo.label
                            color: root.statusInfo.color
                            font.bold: true
                        }
                    }
                    StyledText {
                        Layout.fillWidth: true
                        Layout.maximumWidth: 640
                        text: Fleet.stale ? `The report is out of date (${Fleet.ageText}). Check fleet-health.timer.`
                            : (root.host?.summary ?? "")
                        font.pixelSize: 13
                        color: Theme.fgSurfaceVariant
                        wrapMode: Text.Wrap
                        maximumLineCount: 3
                        elide: Text.ElideRight
                    }
                }
            }

            RowLayout {
                visible: (root.host?.checks.length ?? 0) > 0
                spacing: 16

                // Current readings.
                Card {
                    Layout.alignment: Qt.AlignTop
                    implicitWidth: 300
                    implicitHeight: stats.implicitHeight + 28

                    ColumnLayout {
                        id: stats
                        anchors.top: parent.top
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.margins: 14
                        spacing: 10

                        Repeater {
                            model: root.host?.stats ?? []

                            ColumnLayout {
                                id: stat
                                required property var modelData
                                Layout.fillWidth: true
                                spacing: 3

                                RowLayout {
                                    Layout.fillWidth: true
                                    StyledText {
                                        text: stat.modelData.label
                                        font.pixelSize: 13
                                        color: Theme.fgSurfaceVariant
                                    }
                                    StyledText {
                                        Layout.fillWidth: true
                                        text: stat.modelData.value
                                        font.pixelSize: 14
                                        font.bold: true
                                        horizontalAlignment: Text.AlignRight
                                        elide: Text.ElideLeft
                                    }
                                }
                                Rectangle {
                                    visible: stat.modelData.fraction !== undefined
                                    Layout.fillWidth: true
                                    implicitHeight: 4
                                    radius: 2
                                    color: Theme.alpha(Theme.fgSurface, 0.12)
                                    Rectangle {
                                        width: parent.width * (stat.modelData.fraction ?? 0)
                                        height: parent.height
                                        radius: 2
                                        color: Theme.primary
                                    }
                                }
                                StyledText {
                                    visible: text !== ""
                                    Layout.fillWidth: true
                                    text: stat.modelData.detail
                                    font.pixelSize: 11
                                    color: Theme.fgSurfaceVariant
                                    elide: Text.ElideRight
                                }
                            }
                        }
                    }
                }

                // Every check and its result.
                Card {
                    Layout.alignment: Qt.AlignTop
                    implicitWidth: 360
                    implicitHeight: checks.implicitHeight + 28

                    ColumnLayout {
                        id: checks
                        anchors.top: parent.top
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.margins: 14
                        spacing: 5

                        Repeater {
                            model: root.host?.checks ?? []

                            ColumnLayout {
                                id: check
                                required property var modelData
                                readonly property var info: Fleet.statusInfo(modelData.status)
                                readonly property bool skipped: modelData.status === "skipped"
                                readonly property bool failing: modelData.status === "warning" || modelData.status === "error"
                                Layout.fillWidth: true
                                spacing: 0

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    opacity: check.skipped ? 0.5 : 1

                                    Rectangle {
                                        implicitWidth: 8
                                        implicitHeight: 8
                                        radius: 4
                                        color: check.info.color
                                    }
                                    StyledText {
                                        text: check.modelData.label
                                        font.pixelSize: 13
                                    }
                                    StyledText {
                                        Layout.fillWidth: true
                                        text: check.skipped ? "n/a" : check.modelData.value
                                        font.pixelSize: 13
                                        font.bold: check.failing
                                        color: check.failing ? check.info.color : Theme.fgSurfaceVariant
                                        horizontalAlignment: Text.AlignRight
                                        elide: Text.ElideRight
                                    }
                                }
                                StyledText {
                                    visible: check.failing && text !== ""
                                    Layout.fillWidth: true
                                    Layout.leftMargin: 16
                                    text: check.modelData.detail
                                    font.pixelSize: 11
                                    color: Theme.fgSurfaceVariant
                                    wrapMode: Text.Wrap
                                    maximumLineCount: 2
                                    elide: Text.ElideRight
                                }
                            }
                        }
                    }
                }
            }

            StyledText {
                text: [root.host?.info.os, root.host?.info.kernel, root.host?.info.cpu, Fleet.ageText].filter(Boolean).join("  ·  ")
                font.pixelSize: 11
                color: Theme.fgSurfaceVariant
            }
        }
    }
}
