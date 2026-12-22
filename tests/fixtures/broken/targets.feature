Feature: Blue and orange disagree

  Scenario: Targets
    # step: when-no-blue
    When the user clicks something

    # step: blue-no-when
    Then the user looks at the list

    # step: look-no-orange
    Then the user looks at the detail

    # step: orange-no-look
    Given the user is logged in

    # step: two-whens
    When the user clicks one thing
    And the user clicks another thing
