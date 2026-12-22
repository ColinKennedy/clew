Feature: Quick play

  Scenario: Play the latest version straight away

    # step: play-latest
    Given a shot is selected
    When the user plays the latest version of the shot in the player
      """
      Opens the newest version straight into the player, without choosing one in a list.
      """
    Then the job "playback" finished
