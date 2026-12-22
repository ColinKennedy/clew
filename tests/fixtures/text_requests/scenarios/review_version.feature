Feature: Review the latest version

  Scenario: Open the latest version and read its status
    # step: open-latest
    # example: open the latest version
    # example: open the newest version
    # example: open the most recent version
    # example: open the latest take
    # example: open the newest take
    # example: open the most recent take
    # example: open the latest take for this shot
    # example: open this shot's most recent version
    # example: open the latest version of sh0040
    # example: show the latest version
    # example: let me see the newest version
    # example: let me see the newest take
    # example: find the latest take
    Given a shot is selected
    When the user opens the latest version
      """
      Select the first row in the version list.
      """
    Then the user looks at the version preview
    And a version is selected

    # step: read-status
    # example: read its status
    # example: show its status badge
    # example: read the status badge
    # example: display the status badge
    # example: read the review state
    # example: show the review status
    # example: show its review status
    # example: read the review state of the version
    # example: read the status badge for the newest version
    # example: read this shot's most recent version's status
    # example: tell me what its status badge says
    # example: what's the status badge say on this version
    # example: is this version approved
    # example: is it approved
    # example: is this take approved
    # example: is this version pending review
    # example: where does this version stand in review
    Given a version is selected
    Then the user looks at the status badge
      """
      The badge shows the version's current review status.
      """
