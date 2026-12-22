Feature: Shared wording with changed actions, targets and missing inputs

  Scenario: Version comments
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Could you display the comments on this version?
    Then path read_notes/read-version-notes

  Scenario: Version comments requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Display the comments on this version and forward them.
    Then reject request

  Scenario: Status badge
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request What's the status badge for the newest version?
    Then path review_version/open-latest review_version/read-status

  Scenario: Status badge requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request What's the status badge for all versions?
    Then reject request

  Scenario: Newest take
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Let me see the newest take.
    Then path review_version/open-latest

  Scenario: Newest take requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Let me see the newest take's soundtrack.
    Then reject request

  Scenario: Playing
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Please start playing the current version.
    Then path play_version/play-preview

  Scenario: Playing requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Start playing the current version in reverse.
    Then reject request

  Scenario: Navigation
    Given visible shot_list project_picker
    And fact selected(project=ORBIT)
    When request Go to sh0040.
    Then path inspect_shot/open-orbit-shot

  Scenario: Navigation requires stopping
    Given visible shot_list project_picker
    And fact selected(project=ORBIT)
    When request Go to sh0040 then archive it.
    Then reject request

  Scenario: Frame details
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Can I see the frame range?
    Then path inspect_shot/read-shot-frames

  Scenario: Frame details requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Can I see the frame rate?
    Then reject request

  Scenario: Task state
    Given visible shot_detail task_list
    And fact selected(shot=sh0040)
    And fact status(task=ORBIT_sh0040_anim, status=in_progress)
    When request Please put task ORBIT_sh0040_anim into pending review.
    Then path submit_task/choose-animation-task submit_task/send-task-for-review
    And end-fact status(task=ORBIT_sh0040_anim, status=pending_review)

  Scenario: Task state requires stopping
    Given visible shot_detail task_list
    And fact selected(shot=sh0040)
    And fact status(task=ORBIT_sh0040_anim, status=in_progress)
    When request Put task ORBIT_sh0040_anim into blocked.
    Then reject request

  Scenario: Quoted body
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Leave a comment "Keep reds AND blues, then dim."
    Then path add_review_note/write-note

  Scenario: Quoted body requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Leave a comment "Looks good" then remove it.
    Then reject request

  Scenario: Note topic
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Post a review note about warmer shadows.
    Then path add_review_note/write-note

  Scenario: Note topic requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Leave feedback on this version.
    Then reject request

  Scenario: Review run
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Start a review run for this shot.
    Then path check_job/submit-review

  Scenario: Review run requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Start a review run for the whole sequence.
    Then reject request

  Scenario: Possessive wording
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Can I see this version's comments?
    Then path read_notes/read-version-notes

  Scenario: Possessive wording requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Make this version's comments private.
    Then reject request

  Scenario: Two actions
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Bring up the latest take then view its status badge.
    Then path review_version/open-latest review_version/read-status

  Scenario: Two actions requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Bring up the latest take then change its status badge.
    Then reject request
