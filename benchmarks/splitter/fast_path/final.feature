Feature: Additional requests after fixing the review target

  Scenario: Final 1
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0030_anim_v001)
    When request Please play the newest version of sh0040.
    Then path inspect_shot/open-orbit-shot review_version/open-latest play_version/play-preview

  Scenario: Final 2
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Could you read the notes for the newest version of sh0040?
    Then path read_notes/select-latest-version read_notes/read-version-notes

  Scenario: Final 3
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Could you leave feedback "Cut 17: hold, then fade AND stop."
    Then path add_review_note/write-note

  Scenario: Final 4
    Given visible notes shot_list
    And fact selected(shot=sh0040)
    When request Please kick off a review for the current shot.
    Then path check_job/submit-review

  Scenario: Final 5
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Can I see the notes for this version?
    Then path read_notes/read-version-notes

  Scenario: Final 6
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Please write a review note about the reflections.
    Then path add_review_note/write-note

  Scenario: Final 7
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Watch this version then erase the comments.
    Then reject request

  Scenario: Final 8
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play the newest version of sh0041.
    Then reject request

  Scenario: Final 9
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Leave feedback "Good" then overwrite my last note.
    Then reject request

  Scenario: Final 10
    Given visible notes shot_list
    And fact selected(shot=sh0040)
    When request Start a review job for each shot.
    Then reject request

  Scenario: Final 11
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play both takes in sequence.
    Then reject request

  Scenario: Final 12
    Given visible notes shot_list
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Could you read and remove the notes for this version?
    Then reject request
