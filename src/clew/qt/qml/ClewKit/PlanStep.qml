import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    objectName: "step_" + step.number
    required property var step
    property var plan: ({})
    property var gap: ({})
    property bool current: false
    property bool needsDecision: false
    property bool selected: current
    property bool explanation: false
    property bool rejected: false
    property bool hasRejections: false
    property string unavailable: ""
    property string retryUnavailable: unavailable
    property color muted: palette.mid
    property color line: palette.midlight
    property color accent: palette.highlight
    property color attention: palette.windowText
    property bool dark: palette.window.hslLightness < 0.45
    signal toolRequested(string name, var arguments)
    signal rejectionRequested()

    readonly property bool pending: !step.progress || step.progress === "pending"
    readonly property bool upNext: pending && current && !selected && !step.user_input
    readonly property bool skipped: step.progress === "skipped" && !step.user_input
    readonly property bool verified: step.progress === "verified" || (step.progress === "skipped" && step.user_input)
    readonly property string outcome: {
        if (needsDecision) return qsTr("Needs a response")
        if (upNext) return qsTr("Next")
        if (pending) return current ? (step.user_input ? qsTr("Your action") : qsTr("Current")) : qsTr("Pending")
        if (skipped) return qsTr("Skipped")
        if (verified) return qsTr("Verified")
        if (step.progress === "filled") return qsTr("Gap filled")
        if (step.progress === "adapted") return qsTr("Ran with changes")
        return qsTr("Ran")
    }
    readonly property string progressMark: needsDecision ? "⚠" : skipped ? "–"
        : pending ? (current ? "◉" : "○") : "✓"
    readonly property color progressColor: needsDecision ? attention : skipped ? muted
        : pending ? (current ? (dark ? "#a9d2ff" : "#215c9b") : muted)
        : dark ? "#91dfb6" : "#23663c"
    readonly property var preferredPanels: step.preferred_panels || []
    readonly property bool layoutOutdated: step.layout_outdated === true
    readonly property bool hasLayout: preferredPanels.length > 0 || layoutOutdated
    readonly property bool canReject: unavailable === ""
    readonly property bool hasPreviewView: (plan.viewed_steps || []).indexOf(step.number) >= 0
    readonly property bool hasRunView: (plan.saved_views || []).indexOf(step.number) >= 0
    readonly property bool canRestore: unavailable === "" && (hasPreviewView || hasRunView)
    readonly property string rejectLabel: rejected ? qsTr("Accept") : qsTr("Reject")
    readonly property string rejectHelp: unavailable || (rejected ? qsTr("Keep this step in the plan.")
        : qsTr("Mark this step for replacement when you revise the plan."))
    readonly property string restoreHelp: unavailable
        || (hasRunView ? qsTr("Return to the screen saved after this step completed.")
        : hasPreviewView ? qsTr("Return to the screen saved the first time you viewed this step.")
        : !plan.supports_views ? qsTr("This host does not save views.")
        : plan.supports_previews ? qsTr("No saved view is available. View or run this step to save one.")
        : qsTr("No saved view is available. Run this step to save one."))
    readonly property string continueHelp: unavailable || (hasRejections ? qsTr("Revise or accept the rejected steps first.")
        : plan.question ? qsTr("Answer the open question first.")
        : plan.requires_user_input ? qsTr("Finish the current personal action first.")
        : qsTr("Continue at this step using the current screen."))

    padding: 6
    background: Rectangle {
        radius: 7
        color: root.palette.base
        border.color: root.needsDecision ? root.attention : root.selected ? root.accent : root.line
    }

    contentItem: ColumnLayout {
        spacing: 6
        RowLayout {
            Layout.fillWidth: true
            spacing: 5

            CheckBox {
                id: rejectToggle
                Layout.alignment: Qt.AlignVCenter
                objectName: "reject_" + root.step.number
                checked: !root.rejected
                enabled: root.canReject
                padding: 4
                text: ""
                Accessible.name: qsTr("Keep step %1 in the plan").arg(root.step.number)
                nextCheckState: function() { return checkState }
                onClicked: root.rejectionRequested()
            }
            ControlHelp { control: rejectToggle; text: root.rejectHelp }

            Item {
                id: lineContent
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                implicitHeight: Math.max(stepTitle.implicitHeight, badges.implicitHeight)
                readonly property int gap: 5
                readonly property int minimumTitleWidth: 176
                readonly property bool compactBadge: width < progress.fullWidth
                    + (root.rejected ? rejection.fullWidth + badges.spacing : 0)
                    + (root.hasLayout ? layoutBadge.fullWidth + badges.spacing : 0)
                    + gap + minimumTitleWidth

                Label {
                    id: stepTitle
                    objectName: "stepTitle_" + root.step.number
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(0, Math.min(implicitWidth,
                        lineContent.width - badges.implicitWidth - lineContent.gap))
                    text: root.step.number + ". " + (root.step.text || root.step.intent || "")
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    Accessible.name: text
                    font.bold: root.selected
                    font.strikeout: root.rejected
                }
                ControlHelp { control: stepTitle; text: stepTitle.text }
                Row {
                    id: badges
                    anchors.left: stepTitle.right
                    anchors.leftMargin: stepTitle.width > 0 ? lineContent.gap : 0
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4

                    StatusBadge {
                        id: rejection
                        objectName: "rejectionBadge_" + root.step.number
                        visible: root.rejected
                        compact: lineContent.compactBadge
                        mark: "×"
                        statusText: qsTr("Rejected")
                        color: root.dark ? "#ffaaa0" : "#ae332a"
                    }
                    StatusBadge {
                        id: layoutBadge
                        objectName: "layoutBadge_" + root.step.number
                        visible: root.hasLayout
                        compact: lineContent.compactBadge
                        mark: root.layoutOutdated ? "!" : "★"
                        statusText: root.layoutOutdated ? qsTr("Layout outdated") : qsTr("Preferred")
                        helpText: root.layoutOutdated
                            ? qsTr("This step changed after you saved its layout, so the original layout is used.")
                            : qsTr("Your saved layout for: %1").arg(root.preferredPanels.join(", ").replace(/_/g, " "))
                        color: root.layoutOutdated ? root.attention : root.muted
                    }
                    StatusBadge {
                        id: progress
                        objectName: "progress_" + root.step.number
                        compact: lineContent.compactBadge
                        mark: root.progressMark
                        statusText: root.outcome
                        helpText: root.upNext ? qsTr("Press Next to run this step.")
                            : root.verified ? qsTr("The plan verified that this step was already complete.") : statusText
                        color: root.progressColor
                    }
                }
            }

            ToolButton {
                id: actions
                objectName: "stepMenu_" + root.step.number
                Layout.alignment: Qt.AlignVCenter
                Layout.preferredWidth: 27
                Layout.preferredHeight: 27
                padding: 4
                text: "⋯"
                Accessible.name: qsTr("Actions for step %1").arg(root.step.number)
                onClicked: {
                    if (menu.visible)
                        menu.close()
                    else
                        menu.open()
                }
            }
            ControlHelp { control: actions; text: actions.Accessible.name }

            Menu {
                id: menu
                parent: actions
                y: actions.height
                popupType: Popup.Item
                // Let the button handle clicks on itself before dismissing the menu.
                closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
                MenuItem {
                    id: rejectAction
                    text: root.rejectLabel
                    enabled: root.canReject
                    onTriggered: root.rejectionRequested()
                    ControlHelp { control: rejectAction; text: root.rejectHelp }
                }
                MenuItem {
                    id: viewAction
                    objectName: "view_" + root.step.number
                    text: qsTr("View")
                    enabled: root.unavailable === "" && !!root.plan.supports_previews
                    onTriggered: root.toolRequested("view_plan_step", { step: root.step.number })
                    ControlHelp {
                        control: viewAction
                        text: root.unavailable || (!root.plan.supports_previews ? qsTr("Step previews are unavailable in this host.")
                            : qsTr("Show this step from the current screen."))
                    }
                }
                MenuItem {
                    id: restoreAction
                    objectName: "restore_" + root.step.number
                    text: qsTr("Restore")
                    enabled: root.canRestore
                    Accessible.description: root.restoreHelp
                    readonly property string helpText: root.restoreHelp
                    readonly property bool helpVisible: restoreHint.balloon.visible
                    onTriggered: root.toolRequested(root.hasRunView ? "restore_plan_view" : "restore_step_view",
                                                    { step: root.step.number })
                    ControlHelp { id: restoreHint; control: restoreAction; text: restoreAction.helpText }
                }
                MenuItem {
                    id: originalLayoutAction
                    objectName: "originalLayout_" + root.step.number
                    visible: root.hasLayout
                    height: root.hasLayout ? implicitHeight : 0
                    text: qsTr("Use original layout")
                    enabled: root.unavailable === ""
                    onTriggered: root.toolRequested("use_original_layout", { step: root.step.number })
                    ControlHelp {
                        control: originalLayoutAction
                        text: root.unavailable || qsTr("Remove your saved layout. This takes effect the next time the step runs.")
                    }
                }
                MenuItem {
                    id: continueAction
                    objectName: "continue_" + root.step.number
                    readonly property int currentStep: root.plan.current_step || 0
                    readonly property bool retry: root.skipped && (!currentStep || root.step.number < currentStep)
                    visible: root.plan.phase === "running" && (retry || (root.pending && root.step.number > currentStep))
                    height: visible ? implicitHeight : 0
                    text: retry ? qsTr("Retry") : qsTr("Continue here")
                    enabled: retry ? root.retryUnavailable === ""
                        : root.unavailable === "" && !root.hasRejections && !root.plan.question && !root.plan.requires_user_input
                    onTriggered: root.toolRequested("continue_at_step", { step: root.step.number })
                    ControlHelp {
                        control: continueAction
                        text: continueAction.retry ? (root.retryUnavailable || qsTr("Retry this skipped step.")) : root.continueHelp
                    }
                }
            }
        }

        Label {
            id: actionNote
            objectName: "actionTip_" + root.step.number
            Layout.fillWidth: true
            visible: root.explanation && !!root.step.action_tip
            text: root.step.action_tip || ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: root.dark ? "#9ac8ff" : "#215c9b"
            leftPadding: 8
            background: Rectangle { width: 2; color: actionNote.color }
        }
        ControlHelp { control: actionNote; text: qsTr("Action guidance") }
        Label {
            id: lookNote
            objectName: "lookTip_" + root.step.number
            Layout.fillWidth: true
            visible: root.explanation && !!(root.step.look_tip || root.step.look)
                            && (root.step.look !== root.step.text || !!root.step.look_tip)
            text: root.step.look_tip || root.step.look || ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: root.attention
            leftPadding: 8
            background: Rectangle { width: 2; color: lookNote.color }
        }
        ControlHelp { control: lookNote; text: qsTr("Where to look") }

        GapFiller {
            Layout.fillWidth: true
            visible: !!root.gap.step
            gap: root.gap
            bindings: root.plan.bindings || ({})
            exampleDefaults: root.plan.example_defaults || []
            unavailable: root.unavailable
            attention: root.attention
            onToolRequested: (name, args) => root.toolRequested(name, args)
        }
    }

    component StatusBadge: Label {
        id: badge
        required property bool compact
        required property string mark
        required property string statusText
        property string helpText: statusText
        readonly property real fullWidth: fullBadge.advanceWidth + leftPadding + rightPadding

        text: compact ? mark : fullBadge.text
        Accessible.name: statusText
        Accessible.description: helpText === statusText ? "" : helpText
        font.pixelSize: 11
        leftPadding: 5
        rightPadding: 5
        topPadding: 2
        bottomPadding: 2
        background: Rectangle {
            radius: 5
            color: Qt.rgba(badge.color.r, badge.color.g, badge.color.b, 0.10)
        }

        TextMetrics { id: fullBadge; font: badge.font; text: badge.mark + "  " + badge.statusText }
        ControlHelp { control: badge; text: badge.helpText }
    }
}
