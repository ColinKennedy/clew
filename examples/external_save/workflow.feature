Feature: Register externally edited assets
  Scenario: Model and texture an asset
    # step: navigate
    When the host opens asset "<asset>"
    # step: blender
    When the host opens Blender
    # step: wait-model
    Then the model for asset "<asset>" and edit "<edit>" is saved
    # step: photoshop
    Given the model for asset "<asset>" and edit "<edit>" is saved
    When the host opens Photoshop
    # step: wait-texture
    Then the texture for asset "<asset>" and edit "<edit>" is saved
    # step: register
    Given the texture for asset "<asset>" and edit "<edit>" is saved
    And the model for asset "<asset>" and edit "<edit>" is saved
    When the host registers the model and texture
    Examples:
      | asset | edit    |
      | chair | example |
