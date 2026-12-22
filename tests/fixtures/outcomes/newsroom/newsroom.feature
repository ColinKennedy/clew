Feature: Newsroom
  Scenario Outline: Manage the selected story
    # step: select
    # example: open story <story>
    # example: select story <story>
    When the user selects story "<story>"
    Then story "<story>" is selected

    # step: route
    # example: send the story to copy edit
    # example: move the story to copy edit
    # example: set the story to copy edit
    Given story "<story>" is selected
    When the user sends the story to copy edit
    Then the stage of story "<story>" is "copy_edit"

    # step: clear
    # example: mark the story ready for print
    # example: set the story to ready for print
    # example: clear the story for printing
    Given story "<story>" is selected
    When the user marks the story ready for print
    Then the stage of story "<story>" is "ready_for_print"

    # step: deadline
    # example: show me the deadline
    # example: read the deadline of this story
    Given story "<story>" is selected
    Then the user looks at the deadline of this story

    Examples:
      | story |
      | S99   |
