Feature: Mixer
  Scenario Outline: Manage the selected channel
    # step: select
    # example: select channel <channel>
    # example: open channel <channel>
    # example(ko): 채널 <channel> 선택해줘
    # example(ko): <channel> 채널 열어줘
    When the user selects channel "<channel>"
    Then channel "<channel>" is selected

    # step: silence
    # example: mute the channel
    # example: set the channel to muted
    # example: silence the channel
    # example(ko): 채널 음소거해줘
    # example(ko): 채널을 음소거로 설정해줘
    # example(ko): 이 채널 소리 꺼줘
    Given channel "<channel>" is selected
    When the user mutes the channel
    Then the mode of channel "<channel>" is "muted"

    # step: isolate
    # example: set the channel to solo
    # example: switch the channel to solo
    # example: solo the channel
    # example(ko): 채널을 솔로로 설정해줘
    # example(ko): 채널 솔로로 전환해줘
    # example(ko): 이 채널 솔로 걸어줘
    Given channel "<channel>" is selected
    When the user switches the channel to solo
    Then the mode of channel "<channel>" is "solo"

    # step: meter
    # example: show the gain
    # example: read the gain of this channel
    # example(ko): 게인 보여줘
    # example(ko): 이 채널 게인 알려줘
    Given channel "<channel>" is selected
    Then the user looks at the gain of this channel

    Examples:
      | channel |
      | C1      |
