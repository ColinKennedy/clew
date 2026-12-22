Feature: Inspect shot details

  Scenario: Inspect shot details
    # step: open-orbit-shot
    # example: open shot sh0040
    # example: find shot sh0040
    # example: open sh0040
    # example: open the details for sh0040 from the shot list
    Given project "ORBIT" is selected
    When the user opens shot "sh0040"
    Then shot "sh0040" is selected

    # step: read-shot-frames
    # example: read the frame range
    # example: read its frame range
    # example: read the frame range of shot sh0040
    # example: read the frame range for shot sh0040
    # example: read the frame range on the current shot
    # example: show the shot description
    # example: how many frames is shot sh0040
    # example: how many frames is this shot
    # example: how many frames does the current shot contain
    # example: what frame range does shot sh0040 have
    # example: what frames does sh0040 cover
    # example: what frames does sh0040 cover? pull it up
    # example: for sh0040, which frame does the shot start on and which frame does it end on
    # example: which frame does this shot begin on
    # example: show the final frame number of this shot
    # example: show the first and last frames of this shot
    Given shot "sh0040" is selected
    Then the user looks at the shot description and frame range
