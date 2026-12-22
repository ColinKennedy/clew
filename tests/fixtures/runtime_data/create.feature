Feature: New asset
  Scenario Outline: Create and approve an asset
    # step: create
    # example: create asset <ref>
    When the user creates asset "<ref>"
    Then asset "<ref>" exists

    # step: approve
    # example: approve the new asset <ref>
    Given asset "<ref>" exists
    When the user approves asset "<ref>"
    Then asset "<ref>" is approved

    Examples:
      | ref           |
      | tutorial-item |
