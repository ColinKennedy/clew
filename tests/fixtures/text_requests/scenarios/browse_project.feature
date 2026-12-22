Feature: Browse a project's shots

  Scenario: Browse a project's shots
    # step: choose-project
    # example: choose the ORBIT project
    # example: select the ORBIT project
    # example: switch to the ORBIT project
    # example: pick the ORBIT project
    # example: go into the ORBIT project
    # example: make ORBIT my active project
    Given the user is logged in
    When the user chooses project "ORBIT"
    Then project "ORBIT" is selected

    # step: inspect-shot-list
    # example: show me its list of shots
    # example: show the shot list
    # example: show the list of shots
    # example: which shots do we have in here
    # example: what shots are in this project
    Given project "ORBIT" is selected
    Then the user looks at the list of shots
