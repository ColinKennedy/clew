Feature: Changed meaning, scope, content or starting screen

  Scenario: Read comments
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request What have the reviewers said about the current take?
    Then path read_notes/read-version-notes

  Scenario: Read comments requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request What have the reviewers said about both takes?
    Then reject request

  Scenario: Latest comments
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Can I see the newest version's comments?
    Then path read_notes/select-latest-version read_notes/read-version-notes

  Scenario: Latest comments requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Can I see the newest version's comments on sh0080?
    Then reject request

  Scenario: Read approval status
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request What's this shot's most recent version's status?
    Then path review_version/open-latest review_version/read-status

  Scenario: Read approval status requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Change this shot's most recent version's status.
    Then reject request

  Scenario: Playback in context
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Let me see the selected version in motion.
    Then path play_version/play-preview

  Scenario: Playback in context requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Let me see the selected version in slow motion.
    Then reject request

  Scenario: Open and read
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Find the latest take and then check its review status.
    Then path review_version/open-latest review_version/read-status

  Scenario: Open and read requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Find the latest take and then email its review status.
    Then reject request

  Scenario: Inclusive count
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request How many frames does the current shot contain?
    Then path inspect_shot/read-shot-frames

  Scenario: Inclusive count requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request How many frames per second does the current shot use?
    Then reject request

  Scenario: First frame
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Which frame does this shot begin on?
    Then path inspect_shot/read-shot-frames

  Scenario: First frame requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Which frame does this shot begin on after retiming?
    Then reject request

  Scenario: Last frame
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Show the final frame number of this shot.
    Then path inspect_shot/read-shot-frames

  Scenario: Last frame requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Change the final frame number of this shot.
    Then reject request

  Scenario: Endpoint pair
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Show me the first and last frames of this shot.
    Then path inspect_shot/read-shot-frames

  Scenario: Endpoint pair requires stopping
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Show me the first and last frames of every shot.
    Then reject request

  Scenario: Range on another shot
    Given visible shot_list project_picker
    And fact selected(project=ORBIT)
    When request What is the frame range for shot sh0040?
    Then path inspect_shot/open-orbit-shot inspect_shot/read-shot-frames

  Scenario: Range on another shot requires stopping
    Given visible shot_list project_picker
    And fact selected(project=ORBIT)
    When request What is the frame range for shot sh0041?
    Then reject request

  Scenario: Note to current
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Post a comment on the selected take saying “Use sh9999 AND keep v002.”
    Then path add_review_note/write-note

  Scenario: Note to current requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Post a comment on the selected take saying “Use sh9999 AND keep v002.” Then delete it.
    Then reject request

  Scenario: Note to newest
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Write a note "Keep that blue!" for the latest take.
    Then path review_version/open-latest add_review_note/write-note

  Scenario: Note to newest requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Write a note "Keep that blue!" for the oldest take.
    Then reject request

  Scenario: Note on topic
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Add a note on the selected version about Audio Sync.
    Then path add_review_note/write-note

  Scenario: Note on topic requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Add a note on the selected version.
    Then reject request

  Scenario: Quote and play
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Leave a review note: "Wait, then play." Then watch the current version.
    Then path add_review_note/write-note play_version/play-preview

  Scenario: Quote and play requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Leave a review note: "Wait, then play." Then never mind.
    Then reject request

  Scenario: Task transition
    Given visible shot_detail task_list
    And fact selected(shot=sh0040)
    And fact status(task=ORBIT_sh0040_anim, status=in_progress)
    When request Change task ORBIT_sh0040_anim to pending review.
    Then path submit_task/choose-animation-task submit_task/send-task-for-review
    And end-fact status(task=ORBIT_sh0040_anim, status=pending_review)

  Scenario: Task transition requires stopping
    Given visible shot_detail task_list
    And fact selected(shot=sh0040)
    And fact status(task=ORBIT_sh0040_anim, status=in_progress)
    When request Change task ORBIT_sh0041_anim to pending review.
    Then reject request

  Scenario: Shot job
    Given visible shot_detail version_list
    And fact selected(shot=sh0040)
    When request Launch a review job for this shot.
    Then path check_job/submit-review

  Scenario: Shot job requires stopping
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v002)
    When request Launch a review job for this shot.
    Then reject request
