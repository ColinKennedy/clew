import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Choose which panel changes to keep for later runs, and the step where each one starts.
ColumnLayout {
    id: root
    objectName: "layoutReview"
    property var review: null
    property var steps: []
    property string unavailable: ""
    property color muted: palette.mid
    signal toolRequested(string name, var arguments)

    readonly property var changes: review ? review.changes : []
    readonly property var starts: review ? review.steps : []
    property int chosen: 0

    function panelName(widget) {
        return widget.replace(/_/g, " ")
    }

    function describe(change) {
        const name = panelName(change.widget)
        if (change.change === "hide")
            return qsTr("Keep %1 closed").arg(name)
        if (change.change === "collapse")
            return qsTr("Keep %1 collapsed").arg(name)
        return change.next_to ? qsTr("Show %1 next to %2").arg(name).arg(panelName(change.next_to))
                              : qsTr("Show %1").arg(name)
    }

    function count() {
        let total = 0
        for (let i = 0; i < rows.count; ++i)
            total += rows.itemAt(i) && rows.itemAt(i).kept ? 1 : 0
        chosen = total
    }

    function save() {
        const kept = []
        for (let i = 0; i < rows.count; ++i) {
            const row = rows.itemAt(i)
            if (row.kept)
                kept.push({ widget: root.changes[i].widget, step: row.start })
        }
        toolRequested("prefer_layout", { changes: kept })
    }

    spacing: 6

    Label {
        Layout.fillWidth: true
        text: root.changes.length ? qsTr("Use these changes every time?")
                                  : qsTr("You have not changed the layout during this plan.")
        wrapMode: Text.Wrap
        font.bold: root.changes.length > 0
    }

    Repeater {
        id: rows
        model: root.changes
        onCountChanged: root.count()
        onItemAdded: root.count()

        ColumnLayout {
            id: row
            required property int index
            required property var modelData
            readonly property alias kept: keep.checked
            readonly property int start: root.starts[from.currentIndex] || 0
            Layout.fillWidth: true
            spacing: 2

            CheckBox {
                id: keep
                objectName: "keepLayout_" + row.modelData.widget
                Layout.fillWidth: true
                checked: true
                text: root.describe(row.modelData)
                onCheckedChanged: root.count()
            }
            ControlHelp { control: keep; text: keep.text }
            ComboBox {
                id: from
                objectName: "layoutStart_" + row.modelData.widget
                Layout.fillWidth: true
                Layout.leftMargin: 28
                enabled: keep.checked
                Accessible.name: qsTr("First step for %1").arg(root.panelName(row.modelData.widget))
                model: root.starts.map(number => {
                    const step = root.steps[number - 1] || ({})
                    return qsTr("From step %1: %2").arg(number).arg(step.text || step.intent || "")
                })
                currentIndex: root.starts.indexOf(row.modelData.step)
            }
            ControlHelp {
                control: from
                text: qsTr("The change lasts until a later step changes this panel.")
            }
        }
    }

    Repeater {
        model: root.review ? root.review.notes : []
        Label {
            required property string modelData
            Layout.fillWidth: true
            text: root.panelName(modelData)
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: root.muted
            font.pixelSize: 11
        }
    }

    RowLayout {
        spacing: 5
        Button {
            id: saveButton
            objectName: "saveLayout"
            visible: root.changes.length > 0
            text: qsTr("Save")
            highlighted: true
            enabled: root.unavailable === "" && root.chosen > 0
            onClicked: root.save()
        }
        ControlHelp {
            control: saveButton
            text: root.unavailable || (root.chosen ? qsTr("Use this layout in later runs. Only you see it.")
                                                   : qsTr("Select a change to save."))
        }
        Button {
            id: cancelButton
            objectName: "cancelLayout"
            text: root.changes.length ? qsTr("Cancel") : qsTr("Close")
            enabled: root.unavailable === ""
            onClicked: root.toolRequested("prefer_layout", { changes: [] })
        }
        ControlHelp { control: cancelButton; text: root.unavailable || qsTr("Close without saving.") }
    }
}
