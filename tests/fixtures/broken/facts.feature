Feature: Fact problems

  Scenario: Facts
    # step: only
    Given the moon is full
    Then the user looks at the list
    And everything is great

    # step: tip-on-fact
    Given the user is logged in
      """
      Tips don't belong here.
      """
