Feature: Action and explanation disagree

  Scenario: Targets
    # step: when-no-action
    When the user clicks something

    # step: action-no-when
    Then the user looks at the list

    # step: look-no-explanation
    Then the user looks at the detail

    # step: explanation-no-look
    Given the user is logged in

    # step: two-whens
    When the user clicks one thing
    And the user clicks another thing
