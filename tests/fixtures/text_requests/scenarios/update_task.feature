Feature: Update a shot task

  Scenario Outline: Mark a task in progress
    # step: pick-task
    # example: select task <task>
    # example: switch to task <task>
    # example: pick task <task>
    Given a shot is selected
    When the user selects task "<task>"
    Then task "<task>" is selected

    # step: start-task
    # example: start the task <task>
    # example: mark task <task> as in progress
    # example: set task <task> to in progress
    # example: move task <task> to in progress
    # example: put task <task> into progress
    # example: set the task to in progress
    # example: flip the task over to in progress
    # example: switch the task status to in progress
    # example: begin work on the task
    Given task "<task>" is selected
    When the user changes the task status to in progress
      """
      Choose in progress in the task list.
      """
    Then the status of task "<task>" is "in_progress"

    Examples:
      | task              |
      | ORBIT_sh0040_anim |
