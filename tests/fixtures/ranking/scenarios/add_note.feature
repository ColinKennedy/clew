Feature: Add a note

  Scenario: Add a review note to a version

    # step: open-notes
    Given a version is selected
    When the user opens the notes panel of the version
      """
      Notes are shared with the whole team.
      """

    # step: write-note
    When the user types the note text in the note editor
      """
      Mention the frame number so others can find the problem.
      """

    # step: send-note
    When the user clicks send
    Then the user looks at the note list
      """
      The new note shows at the top of the list.
      """
