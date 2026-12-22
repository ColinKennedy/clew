Feature: Add a review note

  Scenario Outline: Add a review note
    # step: write-note
    # example: add a review note about <body>
    # example: write a review note about <body>
    # example: post a review note about <body>
    # example: leave a review note about <body>
    # example: log a review note about <body>
    # example: add a comment about <body>
    # example: write a note about <body>
    # example: put a comment about <body> on this version
    # example: add a note on the selected version about <body>
    # example: leave feedback on this version about <body>
    # example: leave a review note on this version saying <body>
    # example: post a comment on the selected take saying <body>
    # example: write a note <body> for the latest take
    # example: leave feedback <body>
    # example: leave a comment <body>
    # example: leave a review note: <body>
    # example: log a note <body>
    # example: write a note <body>
    # example: add a note <body>
    Given a version is selected
    When the user adds a review note "<body>"
    Then the user looks at the updated notes

    Examples:
      | body                    |
      | Check the lighting pass |
