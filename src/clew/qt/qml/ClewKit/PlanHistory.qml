import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The host supplies the ordered message references and performs reads off the GUI thread.
Pane {
    id: root
    objectName: "planHistory"
    property int total: 0
    property string scopeKey: ""
    signal summariesRequested(int ticket, int offset, int limit)
    signal stepsRequested(int ticket, string planId, int position, int offset, int limit)

    readonly property int rowHeight: 68
    readonly property int pageSize: 25
    property int ticket: 0
    property int offset: -1
    property int limit: 0
    property var cards: []
    property var selected: null
    property var steps: []
    property int firstStep: 0
    property bool loading: false
    property bool failed: false
    implicitWidth: 420
    implicitHeight: 500

    function refresh() {
        ++ticket
        cards = []
        selected = null
        steps = []
        offset = -1
        limit = 0
        loading = false
        failed = false
        schedule.restart()
    }

    function requestVisible() {
        if (!visible || selected || total <= 0 || list.height <= 0)
            return
        let top = Math.max(0, Math.floor((list.contentY - list.originY) / rowHeight))
        let bottom = Math.min(total, top + Math.ceil(list.height / rowHeight) + 1)
        if (offset >= 0 && top >= offset && bottom <= offset + limit)
            return
        offset = Math.max(0, top - 12)
        limit = Math.min(100, total - offset, bottom - offset + 12)
        cards = []
        loading = true
        failed = false
        summariesRequested(++ticket, offset, limit)
    }

    // Pass null on failure. Answers from earlier scroll positions or chats are ignored.
    function receive(requestId, rows) {
        if (requestId !== ticket || !loading)
            return
        loading = false
        let expected = selected ? Math.min(pageSize, selected.step_count - firstStep) : limit
        failed = !rows || rows.length !== expected
        if (!failed) {
            if (selected)
                steps = Array.from(rows)
            else
                cards = Array.from(rows)
        }
    }

    function readSteps(card, start) {
        selected = card
        steps = []
        firstStep = start
        loading = true
        failed = false
        stepsRequested(++ticket, card.id, card.position, start, pageSize)
    }

    function showRow(index) {
        list.positionViewAtIndex(index, ListView.Beginning)
        schedule.restart()
    }

    onScopeKeyChanged: {
        refresh()
        list.positionViewAtBeginning()
    }
    onTotalChanged: refresh()
    onVisibleChanged: schedule.restart()
    Component.onCompleted: schedule.restart()
    Timer {
        id: schedule
        interval: 16
        onTriggered: root.requestVisible()
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 6
        RowLayout {
            Layout.fillWidth: true
            Button {
                objectName: "backToHistory"
                visible: root.selected !== null
                text: qsTr("Back")
                ToolTip.visible: hovered
                ToolTip.text: qsTr("Return to the same place in the conversation history.")
                onClicked: {
                    ++root.ticket
                    root.selected = null
                    root.steps = []
                    root.failed = false
                    root.loading = false
                    schedule.restart()
                }
            }
            Label {
                Layout.fillWidth: true
                elide: Text.ElideRight
                textFormat: Text.PlainText
                font.bold: true
                text: root.selected ? root.selected.request : qsTr("Plan history")
            }
            BusyIndicator { running: root.loading; implicitWidth: 22; implicitHeight: 22 }
        }
        Label {
            visible: !root.total || root.failed
            text: root.failed ? qsTr("Couldn’t load this page.") : qsTr("No saved plans.")
        }
        Button {
            objectName: "retryHistory"
            visible: root.failed
            text: qsTr("Retry")
            ToolTip.visible: hovered
            ToolTip.text: qsTr("Read this page again without running any steps.")
            onClicked: root.selected ? root.readSteps(root.selected, root.firstStep) : root.refresh()
        }
        ListView {
            id: list
            objectName: "historyRows"
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: !root.selected && root.total > 0
            clip: true
            model: root.total
            reuseItems: true
            cacheBuffer: root.rowHeight * 2
            onContentYChanged: schedule.restart()
            onHeightChanged: schedule.restart()
            ScrollBar.vertical: ScrollBar {}
            delegate: ItemDelegate {
                id: row
                required property int index
                readonly property var card: root.cards[index - root.offset]
                objectName: "historyRow" + index
                width: ListView.view.width
                height: root.rowHeight
                enabled: !!card && card.status !== "unavailable"
                onClicked: root.readSteps(card, 0)
                ToolTip.visible: hovered && enabled
                ToolTip.text: qsTr("Read the saved steps without changing the current plan.")
                contentItem: Column {
                    spacing: 3
                    Label {
                        width: parent.width
                        font.bold: true
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        text: !row.card ? "" : row.card.request || qsTr("Plan unavailable")
                    }
                    Label {
                        width: parent.width
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                        text: !row.enabled ? (row.card ? row.card.guidance || "" : "")
                            : qsTr("Revision %1   ·   %2 of %3 complete   ·   %4")
                              .arg(row.card.revision).arg(row.card.completed_count)
                              .arg(row.card.step_count).arg(row.card.status)
                    }
                }
            }
        }
        ListView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: !!root.selected
            clip: true
            model: root.steps
            ScrollBar.vertical: ScrollBar {}
            delegate: Label {
                required property var modelData
                objectName: "historyStep" + modelData.number
                width: ListView.view.width
                padding: 8
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                text: qsTr("%1. %2   ·   %3").arg(modelData.number)
                      .arg(modelData.title || "").arg(modelData.progress)
            }
        }
        RowLayout {
            visible: !!root.selected && root.selected.step_count > root.pageSize
            Button {
                text: qsTr("Previous")
                enabled: !root.loading && root.firstStep > 0
                ToolTip.visible: hovered
                ToolTip.text: qsTr("Show the previous page of saved steps.")
                onClicked: root.readSteps(root.selected, root.firstStep - root.pageSize)
            }
            Button {
                objectName: "nextHistorySteps"
                text: qsTr("Next")
                enabled: !root.loading && !!root.selected
                         && root.firstStep + root.pageSize < root.selected.step_count
                ToolTip.visible: hovered
                ToolTip.text: qsTr("Show the next page of saved steps.")
                onClicked: root.readSteps(root.selected, root.firstStep + root.pageSize)
            }
        }
    }
}
