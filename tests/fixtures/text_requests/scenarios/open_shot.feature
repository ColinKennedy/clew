Feature: Open a shot

  Scenario Outline: Open a shot and review its latest version

    # step: pick-project
    # example: open project <project>
    # example: select project <project>
    # example: select the <project> project
    # example: switch to project <project>
    # example: switch me over to project <project>
    # example: pick project <project>
    Given the user is logged in
    When the user picks "<project>" in the project picker
      """
      Open the project picker and choose the project you work on.
      """
    Then the user looks at the shot list
      """
      The shot list now shows every shot in this project.
      """
    And project "<project>" is selected

    # step: pick-shot
    # example: open shot <shot>
    # example: open <shot>
    # example: select shot <shot>
    Given project "<project>" is selected
    When the user clicks shot "<shot>" in the shot list
      """
      Click the shot you want to open.
      """
    Then the user looks at the shot detail panel
      """
      Shot details and its versions appear.
      """
    And shot "<shot>" is selected

    # step: pick-version
    Given shot "<shot>" is selected
    When the user clicks the latest version in the version list
      """
      The newest version is at the top.
      """
    Then the user looks at the version preview
      """
      The preview plays the selected version.
      """
    And a version is selected

    # step: check-status
    # Orange only: nothing to do, just something to look at.
    Given a version is selected
    Then the user looks at the version status badge
      """
      Green means approved, yellow means pending review.
      """

    Examples:
      | project | shot   |
      | ORBIT   | sh0040 |
