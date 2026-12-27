# __version__: 1.0.0
Feature: File picker
  Scenario Outline: Open a file
    # step: pick-file
    # example: open file <file>
    # example: pull up <file>
    # example: go to file <file>
    When the user opens file "<file>" in the file list
      """
      Click the row to select the file.
      """
    Then file "<file>" is selected

    Examples:
      | file   |
      | doc040 |
      | doc050 |
