Feature: Unseen wording and starting states

  Scenario: Reserved 1
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play this version.
    Then path play_version/play-preview

  Scenario: Reserved 2
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play every version.
    Then reject request

  Scenario: Reserved 3
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play its soundtrack.
    Then reject request

  Scenario: Reserved 4
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play this version and archive it.
    Then reject request

  Scenario: Reserved 5
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play this version, actually stop.
    Then reject request

  Scenario: Reserved 6
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play ORBIT_sh0040_anim_v999.
    Then reject request

  Scenario: Reserved 7
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Leave feedback "Keep A AND B, then fade."
    Then path add_review_note/write-note

  Scenario: Reserved 8
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Leave feedback "Nice", then delete it.
    Then reject request

  Scenario: Reserved 9
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Could you hit play please?
    Then path play_version/play-preview

  Scenario: Reserved 10
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Show me the notes on this version.
    Then path read_notes/read-version-notes

  Scenario: Reserved 11
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Play the latest version of sh0040.
    Then path review_version/open-latest play_version/play-preview

  Scenario: Reserved 12
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0030_anim_v001)
    When request Read the notes on the latest version of sh0040.
    Then path inspect_shot/open-orbit-shot read_notes/select-latest-version read_notes/read-version-notes

  Scenario: Reserved 13
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play the latest version of sh9999.
    Then reject request

  Scenario: Reserved 14
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Open the latest version of sh0040.
    Then path review_version/open-latest

  Scenario: Reserved 15
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Kick off a review for this shot.
    Then path check_job/submit-review

  Scenario: Reserved 16
    Given visible version_preview shot_detail
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Kick off a review for every shot.
    Then reject request
