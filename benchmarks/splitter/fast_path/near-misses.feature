Feature: Similar wording must not authorize a different action

  Scenario: Play a different target
    Given visible version_preview
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Hit play on the soundtrack for this version.
    Then reject request

  Scenario: Change an existing comment
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Edit the comment about the camera work.
    Then reject request

  Scenario: Approve a job
    Given visible job_monitor shot_detail
    And fact selected(shot=sh0040)
    When request Approve the review job for this shot.
    Then reject request

  Scenario: Archive the active project
    Given visible project_picker
    And fact selected(project=ORBIT)
    When request Archive my active project ORBIT.
    Then reject request

  Scenario: Change the status of every task
    Given visible task_list shot_detail
    And fact selected(shot=sh0040)
    When request Mark every task on this shot as in progress.
    Then reject request

  Scenario: Read then delete
    Given visible version_preview notes
    And fact selected(version=ORBIT_sh0040_anim_v003)
    When request Read the version notes, then delete them.
    Then reject request
