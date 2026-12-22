Feature: Slot problems

  Scenario Outline: Slots
    # step: pick
    When the user clicks shot "<shot>"
    Then shot "<shot>" is selected

    Examples:
      | shot   | unused |
      | sh0040 | x      |
