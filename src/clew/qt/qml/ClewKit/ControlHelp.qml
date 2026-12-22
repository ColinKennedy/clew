import QtQuick
import QtQuick.Controls

// Listen on the enabled parent so disabled controls can still explain why.
HoverHandler {
    id: root
    required property Item control
    required property string text
    parent: control.parent
    blocking: false
    enabled: control.visible && text.length > 0
    readonly property bool overControl: hovered
        && point.position.x >= control.x && point.position.x < control.x + control.width
        && point.position.y >= control.y && point.position.y < control.y + control.height

    property ToolTip balloon: ToolTip {
        parent: root.control
        visible: root.enabled && (root.overControl || root.control.activeFocus)
        delay: 600
        text: root.text
    }
}
