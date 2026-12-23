# __version__: 1.0.0
Feature: Review a version

  Scenario Outline: Play a version of a shot

    # step: filter-shots
    # Blue only: where you act is also where you look.
    Given the user is logged in
    And project "<project>" is selected
    When the user types "<shot>" in the shot list filter
      """
      Narrow the list down to one shot.
      """

    # step: pick-version
    Given shot "<shot>" is selected
    When the user clicks version "<version>"
    Then the user looks at the version preview
      """
      The preview opens next to the list.
      """
    And version "<version>" is selected

    # step: read-status
    # Orange only.
    Given a version is selected
    Then the user looks at the status badge
      """
      Green means approved.
      """

    # step: play
    When the user presses play
    Then the job "playback" finished

    Examples: first
      | project | shot   | version |
      | ORBIT   | sh0040 | v003    |

    Examples: second
      | project | shot   | version |
      | ORBIT   | sh0050 | v001    |
