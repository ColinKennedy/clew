# __version__: 1.0.0
Feature: Shot browser
  Scenario Outline: Open a shot
    # step: pick-shot
    # example: open shot <shot>
    # example: pull up <shot>
    # example: go to shot <shot>
    When the user opens shot "<shot>" in the shot list
      """
      Click the row to select the shot.
      """
    Then shot "<shot>" is selected

    Examples:
      | shot   |
      | sh0040 |
      | sh0050 |
