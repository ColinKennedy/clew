Feature: Read the latest version's notes

  Scenario: Read the latest version's notes
    # step: select-latest-version
    Given a shot is selected
    When the user selects the latest version
    Then a version is selected

    # step: read-version-notes
    # example: read the review notes
    # example: show the review notes
    # example: read the notes for this version
    # example: read the notes on the selected version
    # example: read the comments on this version
    # example: read the notes on this version
    # example: read this version's comments
    # example: read the newest version's comments
    # example: read the latest version's notes
    # example: read the notes for the latest version
    # example: read the notes for the newest version
    # example: read the notes on the latest version
    # example: read the notes on the latest version of sh0040
    # example: read the notes for the newest version of sh0040
    # example: show what people wrote on this shot's latest version
    # example: what are people saying about the newest version
    # example: any comments on the newest version
    # example: what feedback is on the newest version
    # example: open the notes for this version
    # example: any feedback on this version
    # example: what have the reviewers said about the current take
    # example: what did people say about this take
    Given a version is selected
    Then the user looks at the notes for the selected version
