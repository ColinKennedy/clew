import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    objectName: "repeatDecision"
    required property var plan
    required property int step
    required property color attention
    required property bool busy
    signal reviewRequested()
    signal toolRequested(string name, var arguments)

    readonly property bool uncertain: plan.question_kind === "confirm_retry"
    readonly property string questionId: plan.question_id || ""
    readonly property var row: (plan.steps || [])[step - 1] || ({})
    readonly property string title: row.text || row.intent || row.ref || ""
    property string answered: ""
    onBusyChanged: if (!busy) answered = ""
    readonly property bool canAnswer: visible && !busy && questionId !== "" && answered !== questionId

    // Announce only a new decision, not every refresh of the same plan.
    readonly property string announcement: visible ? questionId : ""
    onAnnouncementChanged: if (announcement) Qt.callLater(announceDecision)
    function announceDecision() {
        if (announcement)
            Accessible.announce(heading.text + ". " + question.text)
    }

    padding: 9
    focusPolicy: Qt.NoFocus
    background: Rectangle {
        radius: 7
        color: root.palette.base
        border.color: root.attention
    }
    contentItem: ColumnLayout {
        spacing: 6
        Label {
            id: heading
            objectName: "repeatHeading"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: (root.uncertain ? qsTr("⚠ Step %1 — result unknown") : qsTr("⚠ Step %1 — already completed"))
                .arg(root.step) + (root.title ? "\n" + root.title : "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.bold: true
            color: root.attention
        }
        Label {
            id: question
            objectName: "repeatMessage"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            text: root.plan.question || ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        Flow {
            id: actions
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            spacing: 5
            Answer {
                objectName: "pauseRepeat"
                text: qsTr("Keep paused")
                help: qsTr("Leave the plan paused without running this step again.")
                consent: false
            }
            DecisionButton {
                objectName: "reviewRepeat"
                help: qsTr("Show step %1 without running it.").arg(root.step)
                text: qsTr("Review step %1").arg(root.step)
                enabled: !root.busy
                onClicked: root.reviewRequested()
            }
            DecisionButton {
                objectName: "checkRepeat"
                help: qsTr("Check for a result without repeating the action.")
                text: qsTr("Check again")
                visible: root.uncertain
                enabled: root.canAnswer
                onClicked: root.toolRequested("recheck_plan", {})
            }
            Answer {
                objectName: "confirmRepeat"
                text: root.plan.confirm_label || (root.uncertain
                    ? qsTr("Try step %1 again").arg(root.step) : qsTr("Repeat step %1").arg(root.step))
                help: root.uncertain
                    ? qsTr("Try once more. The first attempt may already have worked.")
                    : (root.plan.confirm_tip || qsTr("Allow this step to run once more."))
                consent: true
            }
        }
    }

    component DecisionButton: Button {
        id: decision
        required property string help
        readonly property bool helpVisible: hint.balloon.visible
        Accessible.description: help
        ControlHelp {
            id: hint
            control: decision
            text: decision.help
        }
    }

    component Answer: DecisionButton {
        id: button
        required property bool consent
        property string pressedQuestion: ""
        enabled: root.canAnswer
        width: Math.min(actions.width, implicitWidth)
        Accessible.name: text
        contentItem: Label {
            text: button.text
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            color: button.palette.buttonText
        }
        // A result or another card can change the question between press and release.
        onPressed: pressedQuestion = root.questionId
        onClicked: {
            if (!root.canAnswer || pressedQuestion !== root.questionId)
                return
            root.answered = pressedQuestion
            root.toolRequested("answer_plan", { yes: consent, question_id: pressedQuestion })
        }
    }
}
