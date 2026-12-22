import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    objectName: "gap_" + (gap.step || 0)
    required property var gap
    property var bindings: ({})
    property var exampleDefaults: []
    property string unavailable: ""
    property color attention: palette.windowText
    signal toolRequested(string name, var arguments)

    readonly property var slots: gap.slots || []
    readonly property var deferred: gap.deferred_slots || []
    readonly property var waitingFor: gap.waiting_for || []
    readonly property bool waiting: deferred.length > 0 || waitingFor.length > 0
    readonly property bool asking: !!gap.awaiting_reply && !!gap.needs_agent && slots.length === 0

    padding: 8
    background: Rectangle {
        radius: 5
        color: Qt.rgba(root.attention.r, root.attention.g, root.attention.b, 0.08)
    }
    contentItem: ColumnLayout {
        spacing: 5

        Label {
            id: gapTitle
            objectName: "gapTitle_" + (root.gap.step || 0)
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: root.slots.length || root.asking ? qsTr("Input needed")
                : root.waiting ? qsTr("Will fill later") : qsTr("Agent assistance")
            font.bold: true
            color: root.attention
        }
        ControlHelp { control: gapTitle; text: qsTr("This step is where the plan first needs this information.") }

        Label {
            id: deferredLabel
            objectName: "deferredGap_" + (root.gap.step || 0)
            Layout.fillWidth: true
            visible: root.waiting
            text: (root.deferred.length ? qsTr("Chosen when needed: %1").arg(root.deferred.join(", ")) : "")
                + (root.deferred.length && root.waitingFor.length ? "\n" : "")
                + (root.waitingFor.length ? qsTr("Waiting for %1").arg(root.waitingFor.join(", ")) : "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        ControlHelp { control: deferredLabel; text: qsTr("The plan will check again when the prerequisite is ready.") }

        Label {
            Layout.fillWidth: true
            visible: text !== ""
            text: root.gap.detail || ((root.gap.facts || []).length ? root.gap.facts.join(", ") : "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        Label {
            Layout.fillWidth: true
            visible: root.unavailable === "" && (root.slots.length > 0 || root.asking)
            text: qsTr("Enter a value here or reply in chat.")
            wrapMode: Text.Wrap
        }

        Repeater {
            model: root.slots.length
            delegate: InputRow {
                required property int index
                readonly property string modelData: root.slots[index] || ""
                Layout.fillWidth: true
                fieldName: "slot_" + modelData
                label: modelData.replace(/_/g, " ")
                    + (root.exampleDefaults.indexOf(modelData) >= 0 ? qsTr(" · example") : "")
                placeholder: root.exampleDefaults.indexOf(modelData) >= 0 ? qsTr("Example value") : qsTr("Enter a value")
                initialValue: root.bindings[modelData] || ""
                onSubmitted: value => {
                    const values = {}
                    values[modelData] = value
                    root.toolRequested("set_slots", { values: values })
                }
            }
        }
        InputRow {
            Layout.fillWidth: true
            visible: root.asking
            fieldName: "gapReply"
            label: qsTr("Reply")
            placeholder: qsTr("Enter the missing detail")
            onSubmitted: value => root.toolRequested("supply_gap_input", { text: value })
        }
    }

    component InputRow: ColumnLayout {
        id: row
        required property string fieldName
        required property string label
        required property string placeholder
        property string initialValue: ""
        readonly property var valueSource: [fieldName, initialValue]
        signal submitted(string value)
        spacing: 3
        onValueSourceChanged: if (field) field.text = initialValue

        function submit() {
            const value = field.text.trim()
            if (save.enabled)
                submitted(value)
        }

        Label { text: row.label; textFormat: Text.PlainText }
        RowLayout {
            Layout.fillWidth: true
            TextField {
                id: field
                objectName: row.fieldName
                Layout.fillWidth: true
                Layout.minimumWidth: 35
                enabled: root.unavailable === ""
                placeholderText: row.placeholder
                Accessible.name: row.label
                onAccepted: row.submit()
                Component.onCompleted: text = row.initialValue
            }
            ControlHelp { control: field; text: root.unavailable || qsTr("Type a value for %1.").arg(row.label) }
            Button {
                id: save
                text: qsTr("Set")
                enabled: field.enabled && field.text.trim() !== "" && field.text.trim() !== row.initialValue
                onClicked: row.submit()
            }
            ControlHelp {
                control: save
                text: root.unavailable || (save.enabled ? qsTr("Apply this value to the plan.") : qsTr("Enter a new value first."))
            }
        }
    }
}
