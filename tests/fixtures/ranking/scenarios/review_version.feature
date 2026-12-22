Feature: Review a version

  Scenario Outline: Play a version of a shot

    # step: open-versions
    Given shot "<shot>" is selected
    When the user opens the versions tab of the shot
      """
      Every published version of the shot is listed here.
      """

    # step: pick-version
    When the user clicks version "<version>" in the version list
    Then the user looks at the version preview
      """
      The preview opens next to the list.
      """
    And version "<version>" is selected

    # step: read-status
    Given a version is selected
    Then the user looks at the review status badge of the version
      """
      Green means approved, orange means changes were requested.
      """

    # step: play-version
    Given a version is selected
    When the user presses play in the version preview
    Then the job "playback" finished

    Examples:
      | shot   | version |
      | sh0040 | v003    |
