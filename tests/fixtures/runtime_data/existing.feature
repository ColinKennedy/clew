Feature: Existing asset
  Scenario Outline: Inspect and approve an existing asset
    # step: inspect
    # example: inspect asset <ref>
    Given asset "<ref>" exists
    When the user inspects asset "<ref>"
    Then asset "<ref>" was inspected

    # step: approve
    # example: approve the inspected asset <ref>
    Given asset "<ref>" was inspected
    When the user approves asset "<ref>"
    Then asset "<ref>" is approved

    Examples:
      | ref           |
      | tutorial-item |
