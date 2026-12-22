Feature: Deterministic fast path challenge
  Scenario: Preview the open version
    Given visible version_preview
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Please play this version.
    Then path play_version/play-preview

  Scenario: Preview from colloquial wording
    Given visible version_preview
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Put on the preview for this version.
    Then path play_version/play-preview

  Scenario: Write a note about color
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Add a review note about the color grading.
    Then path add_review_note/write-note

  Scenario: Comment using an authored frame
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Post a comment about the camera motion.
    Then path add_review_note/write-note

  Scenario: Read open version notes
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Read the notes for this version.
    Then path read_notes/read-version-notes

  Scenario: Read an open shot's frames
    Given visible shot_detail
    And fact selected(shot=sh0040)
    When request Read the frame range of shot sh0040.
    Then path inspect_shot/read-shot-frames

  Scenario: Open shot then read frames
    Given visible project_picker shot_list
    And fact selected(project=ORBIT)
    When request Open shot sh0040, then read its frame range.
    Then path inspect_shot/open-orbit-shot inspect_shot/read-shot-frames
    And end-open shot_detail

  Scenario: Queue an ordinary review
    Given visible job_monitor shot_detail
    And fact selected(shot=sh0040)
    When request Please submit a review job for the current shot.
    Then path check_job/submit-review

  Scenario: Open a version without reading notes
    Given visible version_list shot_detail
    And fact selected(shot=sh0040)
    When request Open the most recent version.
    Then path review_version/open-latest

  Scenario: Two compatible supported actions
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Add a review note about shadows, then play the selected version.
    Then path add_review_note/write-note play_version/play-preview

  Scenario: Unsupported playback target
    Given visible version_preview
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play the audio track for the selected version.
    Then reject request

  Scenario: Unsupported scope
    Given visible version_preview
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play every version in the list.
    Then reject request

  Scenario: Unsupported print action
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Print the review notes for this version.
    Then reject request

  Scenario: Unsupported project action
    Given visible project_picker
    And fact logged_in()
    When request Close the ORBIT project.
    Then reject request

  Scenario: Unsupported edit
    Given visible shot_detail
    And fact selected(shot=sh0040)
    When request Shorten the frame range for sh0040.
    Then reject request

  Scenario: Unsupported note action
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Remove the review note about lighting.
    Then reject request

  Scenario: Supported action followed by unsupported action
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Read the version notes and email them to the team.
    Then reject request

  Scenario: Retract playback
    Given visible version_preview
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Play this version. Actually, never mind.
    Then reject request

  Scenario: Unauthorized replacement
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Add a review note about lighting, actually no, pin the old note instead.
    Then reject request

  Scenario: Unsupported job action
    Given visible job_monitor shot_detail
    And fact selected(shot=sh0040)
    When request Share the review job results with the team by email.
    Then reject request
