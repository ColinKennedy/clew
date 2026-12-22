Feature: Open a shot

  Scenario Outline: Open a shot from the shot list

    # step: pick-project
    Given the user is logged in
    When the user picks project "<project>" in the project picker
      """
      Every shot lives in a project, so pick the project first.
      """
    Then project "<project>" is selected

    # step: filter-shots
    Given project "<project>" is selected
    When the user types "<shot>" in the shot list filter
      """
      Narrow the list down to one shot.
      """

    # step: open-shot
    When the user double-clicks shot "<shot>" in the shot list
    Then the user looks at the shot detail panel
      """
      Frame range, description and assignees of the shot.
      """
    And shot "<shot>" is selected

    Examples:
      | project | shot   |
      | ORBIT   | sh0040 |
