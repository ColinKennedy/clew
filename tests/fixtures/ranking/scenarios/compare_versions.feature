Feature: Compare versions

  Scenario Outline: Compare two versions side by side

    # step: open-versions
    Given shot "<shot>" is selected
    When the user opens the versions tab of the shot
      """
      Every published version of the shot is listed here.
      """

    # step: pick-pair
    When the user ctrl-clicks versions "<first>" and "<second>" in the version list
      """
      Hold ctrl to pick two versions at once.
      """
    Then the user looks at the side by side comparison view
      """
      Both versions play in sync, wipe between them with the slider.
      """

    Examples:
      | shot   | first | second |
      | sh0040 | v002  | v003   |
