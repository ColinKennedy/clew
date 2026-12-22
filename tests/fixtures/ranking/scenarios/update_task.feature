Feature: Update a task

  Scenario Outline: Set the status of my task

    # step: open-tasks
    Given shot "<shot>" is selected
    When the user opens the task list of the shot

    # step: pick-task
    Given task "<task>" is assigned to me
    When the user clicks task "<task>" in the task list
    Then the user looks at the task detail
    And task "<task>" is selected

    # step: set-status
    Given a task is selected
    When the user sets the task status to "<status>" in the status menu
      """
      Only statuses allowed for your department are listed.
      """
    Then the status of task "<task>" is "<status>"

    Examples:
      | shot   | task     | status |
      | sh0040 | lighting | WIP    |
