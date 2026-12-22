Feature: Asset versions
  Scenario Outline: Create and approve a new version
    # step: create-version
    # example: create a new version of asset <parent>
    Given asset "<parent>" exists
    When the user creates a version of asset "<parent>"
    Then version "<ref>" belongs to asset "<parent>"

    # step: approve-version
    # example: approve the new version
    Given version "<ref>" belongs to asset "<parent>"
    When the user approves version "<ref>"
    Then asset "<ref>" is approved

    Examples:
      | parent          | ref              |
      | tutorial-parent | tutorial-version |
