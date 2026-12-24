import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Pane {
    id: root
    objectName: "planReview"

    property var plan: ({})
    property var rejected: []
    property bool live: true
    property bool controlClickRunsPlan: false
    property bool allowDeniedActions: true
    property bool busy: false
    property bool expanded: false
    signal toolRequested(string name, var arguments)
    signal rejectionRequested(int step)

    readonly property var steps: plan.steps || []
    readonly property var gaps: plan.gaps || []
    readonly property int current: plan.current_step || 0
    property int browsedStep: 0
    readonly property string planKey: JSON.stringify([plan.request, plan.phase, plan.revision])
    readonly property bool needsAttention: !!plan.question || !!plan.requires_user_input
        || plan.status === "waiting" || plan.status === "needs_gap" || plan.status === "error"
    // The tracker points to the next action. The bar shows the last step the user ran,
    // unless a pending step needs their attention now.
    readonly property int executionStep: current > 1 && !needsAttention ? current - 1 : current
    readonly property int selectedStep: Math.min(steps.length, browsedStep || executionStep
        || (plan.status === "done" ? steps.length : 1))
    readonly property var selectedStepData: steps[selectedStep - 1] || ({})
    readonly property string selectedStepText: selectedStepData.text || selectedStepData.intent || ""
    readonly property bool proposing: plan.phase === "proposal"
    readonly property bool running: plan.phase === "running"
    readonly property bool denied: plan.phase === "denied"
    readonly property bool canActOnDenied: denied && allowDeniedActions && !busy
    readonly property bool executing: live && running && current > 0
    readonly property bool viewing: executing && selectedStep !== executionStep
    readonly property bool explaining: plan.explanation_mode === true
    readonly property bool canAct: live && !busy
    readonly property bool canReview: live && steps.length > 0 && (proposing || running)
    readonly property bool needsInput: gaps.some(gap => gap.awaiting_reply || (gap.slots || []).length > 0)
    readonly property bool needsAgent: gaps.some(gap => gap.needs_agent && !(gap.waiting_for || []).length)
    readonly property bool deferred: gaps.some(gap => (gap.deferred_slots || []).length || (gap.waiting_for || []).length)
    readonly property bool recheckDeferred: plan.status === "waiting"
        && gaps.some(gap => gap.step === current && (gap.waiting_for || []).length > 0)
    // Comparing text keeps the user's choices when the host sends the same review again.
    readonly property string layoutReviewKey: JSON.stringify(live && running && plan.layout_review || null)
    readonly property var layoutReview: JSON.parse(layoutReviewKey)
    readonly property bool dark: palette.window.hslLightness < 0.45
    readonly property color cardColor: dark ? "#1d2837" : "#f5f8fc"
    readonly property color muted: dark ? "#a8b4c4" : "#506078"
    readonly property color line: dark ? "#465467" : "#d4deeb"
    readonly property color attention: dark ? "#f8ca83" : "#864800"
    readonly property color danger: dark ? "#ffaaa0" : "#ae332a"
    onCurrentChanged: browsedStep = 0
    onPlanKeyChanged: browsedStep = 0

    readonly property string unavailable: !live ? qsTr("This card is from an earlier plan.")
                                                   : busy ? qsTr("Wait for the current action to finish.") : ""
    readonly property string retryUnavailable: unavailable
        || (rejected.length > 0 ? qsTr("Revise or accept the rejected steps first.") : "")
    readonly property string advanceUnavailable: retryUnavailable
        || (plan.question ? qsTr("Answer the open question first.")
            : plan.status === "waiting" && !recheckDeferred ? qsTr("This step is waiting for a result.") : "")
    readonly property string stage: denied ? qsTr("Denied")
        : !live && plan.background ? (plan.ready ? qsTr("Ready in background") : qsTr("Waiting in background"))
        : !live ? qsTr("Earlier plan")
        : proposing ? qsTr("Proposal")
        : plan.status === "done" ? qsTr("Complete")
        : plan.status === "waiting" ? qsTr("Waiting")
        : plan.status === "offered" ? qsTr("Ready to resume")
        : plan.status === "paused" ? qsTr("Paused")
        : plan.status === "error" ? qsTr("Stopped")
        : plan.question ? qsTr("Needs a response")
        : current && plan.requires_user_input ? qsTr("Your action needed")
        : current === 1 && !needsAttention ? qsTr("Ready")
        : running ? qsTr("In progress") : qsTr("Plan closed")
    readonly property string summary: plan.request || (plan.intents || []).join(" · ") || qsTr("Plan")
    readonly property string issue: plan.status === "error" ? qsTr("Action failed")
        : needsInput ? qsTr("Needs input") : needsAgent ? qsTr("Needs agent help")
        : plan.question ? qsTr("Needs a response")
        : deferred ? qsTr("Values will be filled later") : ""

    function requestStepTool(name, args) {
        if (name === "view_plan_step" || name === "restore_step_view" || name === "restore_plan_view")
            browsedStep = args.step
        else if (name === "continue_at_step")
            browsedStep = 0
        toolRequested(name, args)
    }

    function navigationTool(number, preferRestore) {
        if (!live || !running || number < 1 || number > steps.length)
            return ""
        if (!preferRestore && plan.supports_previews)
            return "view_plan_step"
        if ((plan.saved_views || []).indexOf(number) >= 0)
            return "restore_plan_view"
        if ((plan.viewed_steps || []).indexOf(number) >= 0)
            return "restore_step_view"
        return plan.supports_previews ? "view_plan_step" : ""
    }

    function navigate(number, tool) {
        if (tool)
            requestStepTool(tool, { step: number })
        else
            browsedStep = number
    }

    function navigationHelp(number, tool) {
        if (tool && unavailable)
            return unavailable
        if (tool === "view_plan_step")
            return qsTr("View step %1 from the current screen.").arg(number)
        if (tool)
            return qsTr("Restore the saved screen for step %1.").arg(number)
        return qsTr("Browse step %1.").arg(number)
    }

    padding: 12
    focusPolicy: Qt.NoFocus
    background: Rectangle {
        radius: 10
        color: root.cardColor
        border.color: root.line
    }

    contentItem: ColumnLayout {
        spacing: 9

        RowLayout {
            Layout.fillWidth: true
            spacing: 7

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                Label {
                    objectName: "planStage"
                    Layout.fillWidth: true
                    text: root.stage + (root.proposing ? (root.steps.length === 1 ? qsTr(" · 1 step")
                        : qsTr(" · %1 steps").arg(root.steps.length)) : "")
                    textFormat: Text.PlainText
                    color: root.muted
                    font.pixelSize: 11
                }
                Label {
                    id: title
                    objectName: "planTitle"
                    Layout.fillWidth: true
                    text: root.summary
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    maximumLineCount: root.expanded ? 2147483647 : 3
                    elide: Text.ElideRight
                    font.bold: true
                }
                ControlHelp { control: title; text: root.summary }
            }

            ToolButton {
                id: disclosure
                objectName: "expandPlan"
                readonly property bool helpVisible: disclosureHint.balloon.visible
                text: root.expanded ? "▴" : "▾"
                Accessible.name: root.expanded ? qsTr("Collapse plan") : qsTr("Expand plan")
                onClicked: root.expanded = !root.expanded
            }
            ControlHelp { id: disclosureHint; control: disclosure; text: disclosure.Accessible.name }
        }

        Label {
            id: statusBadge
            objectName: "planGapStatus"
            Layout.fillWidth: true
            visible: root.issue !== ""
            text: (root.needsInput || root.needsAgent || root.plan.question || root.plan.status === "error"
                  ? "⚠  " : "◷  ")
                  + root.issue
            wrapMode: Text.Wrap
            color: root.plan.status === "error" ? root.danger : root.attention
            font.bold: true
            font.pixelSize: 11
        }
        ControlHelp {
            control: statusBadge
            text: qsTr("Expand for details and available actions.")
        }

        RowLayout {
            visible: root.live && root.proposing
            spacing: 5
            ActionButton {
                objectName: "approveButton"
                text: qsTr("Approve")
                highlighted: true
                enabled: root.canAct && !root.rejected.length && root.plan.covered !== false
                help: root.unavailable || (root.rejected.length ? qsTr("Revise or accept the rejected steps first.")
                    : root.plan.covered === false ? qsTr("No guided steps are available to approve.")
                    : root.controlClickRunsPlan ? qsTr("Approve the steps. Ctrl-click to run until blocked.")
                    : qsTr("Approve the steps and start the plan."))
                onClicked: root.toolRequested("approve_plan", {})

                MouseArea {
                    anchors.fill: parent
                    enabled: root.controlClickRunsPlan
                    onPressed: mouse => { mouse.accepted = (mouse.modifiers & Qt.ControlModifier) !== 0 }
                    onClicked: root.toolRequested("approve_plan", {run_through: true})
                }
            }
            ActionButton {
                objectName: "denyButton"
                text: qsTr("Deny")
                enabled: root.canAct
                help: root.unavailable || qsTr("Close this proposal.")
                onClicked: root.toolRequested("discard_plan", {})
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            z: navigationSlot.stickyOffset > 0 ? 1 : 0
            visible: root.steps.length > 0 && (root.running || root.expanded)
            spacing: 4

            Item {
                id: navigationSlot
                Layout.fillWidth: true
                implicitHeight: stepNavigation.implicitHeight
                z: stickyOffset > 0 ? 1 : 0

                readonly property real stickyOffset: {
                    if (!root.live || !root.running || !root.expanded)
                        return 0

                    let top = 0
                    let available = 0
                    for (let item = navigationSlot; item; item = item.parent) {
                        if (item === root)
                            available = root.height - top - height - root.bottomPadding
                        // Include the content item's offset, which changes as the viewport scrolls.
                        if (item instanceof Flickable)
                            return Math.max(0, Math.min(-top, available))
                        top += item.y
                    }
                    return 0
                }

                Rectangle {
                    width: parent.width
                    height: parent.height
                    y: navigationSlot.stickyOffset
                    color: root.cardColor

                    RowLayout {
                        id: stepNavigation
                        width: parent.width
                        spacing: 5
                        readonly property bool compact: width < 230

                        ActionButton {
                            id: previous
                            objectName: "previousStep"
                            Layout.preferredWidth: stepNavigation.compact ? 28
                                : Math.max(implicitWidth, next.implicitWidth)
                            text: stepNavigation.compact ? "‹" : qsTr("Previous")
                            Accessible.name: qsTr("Previous")
                            readonly property int destination: root.selectedStep - 1
                            readonly property string viewTool: root.navigationTool(
                                destination, root.plan.previous_step_action !== "view")
                            readonly property var previousStepData: root.steps[destination - 1] || ({})
                            readonly property bool retry: root.live && root.running && previousStepData.progress === "skipped"
                                && !previousStepData.user_input && (!root.current || destination < root.current)
                            enabled: !root.proposing && destination > 0
                                && (retry ? root.retryUnavailable === "" : !viewTool || root.canAct)
                            help: root.proposing ? qsTr("Approve the plan before moving between steps.")
                                : destination <= 0 ? qsTr("This is the first step.")
                                : retry ? (root.retryUnavailable || qsTr("Retry the previous skipped step."))
                                : root.navigationHelp(destination, viewTool)
                            onClicked: {
                                if (retry) {
                                    root.expanded = true
                                    root.requestStepTool("continue_at_step", { step: destination })
                                } else {
                                    root.navigate(destination, viewTool)
                                }
                            }
                        }
                        Label {
                            id: stepPosition
                            objectName: "stepPosition"
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.Wrap
                            text: (root.viewing ? qsTr("Viewing step %1 of %2") : qsTr("Step %1 of %2"))
                                  .arg(next.starting && !root.browsedStep ? 0 : root.selectedStep).arg(root.steps.length)
                            readonly property string helpText: root.selectedStepText || text
                            Accessible.description: helpText
                            font.bold: true
                        }
                        ControlHelp { control: stepPosition; text: stepPosition.helpText }
                        ActionButton {
                            id: next
                            objectName: "advanceButton"
                            Layout.preferredWidth: stepNavigation.compact ? 28
                                : Math.max(previous.implicitWidth, implicitWidth)
                            readonly property bool returning: root.viewing && root.selectedStep > root.executionStep
                            readonly property bool advancing: root.executing && !root.viewing
                            readonly property int destination: returning ? root.executionStep : root.selectedStep + 1
                            readonly property string viewTool: root.navigationTool(destination, false)
                            readonly property bool starting: root.executing && root.current === 1 && !root.needsAttention
                            readonly property bool finishing: root.executing && root.selectedStep === root.steps.length
                            readonly property string actionText: returning ? qsTr("Return")
                                : advancing && starting ? qsTr("Start") : advancing && finishing ? qsTr("Finish") : qsTr("Next")
                            text: stepNavigation.compact
                                ? (returning ? "↩" : advancing && starting ? "▶" : advancing && finishing ? "✓" : "›")
                                : actionText
                            Accessible.name: actionText
                            enabled: !root.proposing && (advancing ? root.advanceUnavailable === ""
                                : destination <= root.steps.length && (!viewTool || root.canAct))
                            highlighted: advancing
                            help: root.proposing ? qsTr("Approve the plan before moving between steps.")
                                : !advancing ? (destination > root.steps.length ? qsTr("This is the last step.")
                                    : root.navigationHelp(destination, viewTool))
                                : root.advanceUnavailable || (root.recheckDeferred ? qsTr("Check whether the deferred input is ready.")
                                  : root.plan.requires_user_input ? qsTr("Check your action before continuing.")
                                  : qsTr("Run step %1 using the current screen.").arg(root.current))
                            onClicked: {
                                if (advancing)
                                    root.toolRequested("advance_plan", {})
                                else
                                    root.navigate(destination, viewTool)
                            }
                        }
                    }
                }
            }

            Label {
                id: stepInView
                objectName: "stepInView"
                Layout.fillWidth: true
                visible: root.expanded && root.browsedStep !== 0
                text: root.selectedStepText
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
                color: root.muted
            }
            ControlHelp { control: stepInView; text: stepInView.text }
        }

        Flow {
            id: primaryActions
            Layout.fillWidth: true
            visible: root.live && ((root.running && root.current > 0 && root.plan.requires_user_input)
                || (root.expanded && root.plan.explanation_mode != null))
            spacing: 5

            ActionButton {
                objectName: "locateButton"
                visible: root.running && root.current > 0 && !!root.plan.requires_user_input
                text: qsTr("Show me where")
                enabled: root.canAct && !!root.plan.supports_previews
                help: root.unavailable || (root.plan.supports_previews ? qsTr("Show where to do the current action.")
                    : qsTr("This host does not provide step previews."))
                onClicked: root.requestStepTool("view_plan_step", { step: root.current })
            }
            CheckBox {
                id: explanation
                objectName: "explanationMode"
                visible: root.expanded && root.plan.explanation_mode != null
                enabled: root.canAct
                checked: root.explaining
                nextCheckState: function() {
                    root.toolRequested("set_explanation_mode", { enabled: !root.explaining })
                    return checkState
                }
                text: qsTr("Explanation mode")
            }
            ControlHelp {
                control: explanation
                text: root.unavailable || qsTr("Show blue action and orange look guidance as the plan proceeds.")
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            visible: root.expanded

            CheckBox {
                id: autoContinue
                objectName: "autoContinueAfterWait"
                visible: root.live && root.plan.auto_continue_after_wait != null
                enabled: root.canAct
                checked: root.plan.auto_continue_after_wait === true
                text: qsTr("Auto-Continue")
                nextCheckState: function() {
                    root.toolRequested("configure_auto_continue", { auto_continue_after_wait: !checked })
                    return checkState
                }
            }
            ControlHelp {
                control: autoContinue
                text: qsTr("Resume when the host sees the external result. Leave off to ask before continuing.")
            }
            spacing: 7

            Label {
                objectName: "planGuidance"
                Layout.fillWidth: true
                visible: text !== ""
                text: root.plan.guidance || ""
                color: root.attention
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            Label {
                objectName: "planQuestion"
                Layout.fillWidth: true
                visible: root.live && text !== ""
                text: root.plan.question || ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: root.attention
            }
            Flow {
                Layout.fillWidth: true
                visible: root.live && !!root.plan.question
                spacing: 5
                ActionButton {
                    objectName: "answerPlanYes"
                    visible: !root.plan.pending_choice
                    text: root.plan.question_kind === "gap_unverified" ? qsTr("Skip step") : qsTr("Yes")
                    enabled: root.canAct
                    help: root.unavailable || qsTr("Answer yes to the plan question.")
                    onClicked: root.toolRequested("answer_plan", { yes: true })
                }
                ActionButton {
                    text: root.plan.pending_choice ? qsTr("Pause") : qsTr("No")
                    enabled: root.canAct
                    help: root.unavailable || qsTr("Pause the plan while this question is open.")
                    onClicked: root.toolRequested("answer_plan", { yes: false })
                }
            }

            Repeater {
                model: root.steps.length
                PlanStep {
                    required property int index
                    Layout.fillWidth: true
                    step: root.steps[index]
                    gap: root.gaps.find(item => item.step === step.number) || ({})
                    plan: root.plan
                    current: root.running && root.current === step.number
                    selected: root.selectedStep === step.number
                    explanation: root.explaining
                    rejected: root.rejected.indexOf(step.number) >= 0
                    hasRejections: root.rejected.length > 0
                    unavailable: root.unavailable
                    retryUnavailable: root.retryUnavailable
                    muted: root.muted
                    line: root.line
                    accent: root.palette.highlight
                    attention: root.attention
                    dark: root.dark
                    onToolRequested: (name, args) => root.requestStepTool(name, args)
                    onRejectionRequested: root.rejectionRequested(step.number)
                }
            }

            RowLayout {
                Layout.fillWidth: true
                visible: root.canReview || root.denied
                spacing: 5
                TextField {
                    id: note
                    objectName: "planNote"
                    Layout.fillWidth: true
                    enabled: root.canAct || root.canActOnDenied
                    placeholderText: qsTr("Tell us what to change")
                    Accessible.name: qsTr("Plan correction")
                    Connections {
                        target: root
                        function onPlanKeyChanged() { note.clear() }
                    }
                }
                ControlHelp {
                    control: note
                    text: root.denied ? qsTr("Describe what the new plan should do.")
                                      : root.unavailable || qsTr("Describe what you want the revised plan to do.")
                }
                ActionButton {
                    objectName: "reviseButton"
                    visible: root.canReview
                    text: root.rejected.length ? qsTr("Revise (%1 rejected)").arg(root.rejected.length) : qsTr("Revise")
                    enabled: root.canAct && (root.rejected.length > 0 || note.text.trim() !== "")
                    help: root.unavailable || (enabled ? qsTr("Revise from the current screen. Previous actions stay applied.")
                                                       : qsTr("Reject a step or enter a correction first."))
                    onClicked: root.toolRequested("revise_plan", { rejected_steps: root.rejected, note: note.text.trim() })
                }
                ActionButton {
                    objectName: "reviseDeniedButton"
                    visible: root.denied
                    text: qsTr("New Plan")
                    enabled: root.canActOnDenied && note.text.trim() !== ""
                    help: qsTr("Use the correction to create a separate proposal.")
                    onClicked: root.toolRequested("revise_plan", {
                        denied_plan: root.plan.denied_plan, rejected_steps: [], note: note.text.trim()
                    })
                }
            }
        }
        LayoutReview {
            Layout.fillWidth: true
            visible: root.layoutReview !== null
            review: root.layoutReview
            steps: root.steps
            unavailable: root.unavailable
            muted: root.muted
            onToolRequested: (name, args) => root.toolRequested(name, args)
        }
        RowLayout {
            Layout.fillWidth: true
            visible: (root.live && root.running) || root.denied
            ActionButton {
                objectName: "denyApprovedButton"
                visible: root.live && root.running
                text: qsTr("Deny")
                enabled: root.canAct
                help: root.unavailable || qsTr("Stop this plan. Actions already applied stay in place.")
                onClicked: root.toolRequested("deny_plan", {})
            }
            ActionButton {
                objectName: "preferLayoutButton"
                visible: root.live && root.running && root.plan.supports_layouts === true
                    && root.layoutReview === null
                text: qsTr("Prefer layout")
                enabled: root.canAct
                help: root.unavailable || qsTr("Choose which of your layout changes to use every time.")
                onClicked: root.toolRequested("review_layout", {})
            }
            ActionButton {
                objectName: "reapproveButton"
                visible: root.denied
                text: qsTr("Re-Approve")
                enabled: root.canActOnDenied
                help: qsTr("Resume this plan from the current workspace.")
                onClicked: root.toolRequested("reapprove_plan", { denied_plan: root.plan.denied_plan })
            }
        }
    }

    component ActionButton: Button {
        id: action
        required property string help
        readonly property bool helpVisible: hint.balloon.visible
        Accessible.description: help
        ControlHelp { id: hint; control: action; text: action.help }
    }
}
