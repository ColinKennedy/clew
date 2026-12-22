Feature: Mixer
  Scenario Outline: Manage the selected channel
    # step: select
    # example: select channel <channel>
    # example: open channel <channel>
    When the user selects channel "<channel>"
    Then channel "<channel>" is selected

    # step: silence
    # example: mute the channel
    # example: set the channel to muted
    # example: silence the channel
    Given channel "<channel>" is selected
    When the user mutes the channel
    Then the mode of channel "<channel>" is "muted"

    # step: isolate
    # example: set the channel to solo
    # example: switch the channel to solo
    # example: solo the channel
    Given channel "<channel>" is selected
    When the user switches the channel to solo
    Then the mode of channel "<channel>" is "solo"

    # step: meter
    # example: show the gain
    # example: read the gain of this channel
    Given channel "<channel>" is selected
    Then the user looks at the gain of this channel

    Examples:
      | channel |
      | C1      |
