Feature: Pending-review transition starting unsatisfied
  Scenario: B12b
    Given visible task_list shot_detail
    And fact selected(shot=sh0040)
    And fact status(task=ORBIT_sh0040_anim, status=in_progress)
    When request Move ORBIT_sh0040_anim to pending review.
    Then path submit_task/choose-animation-task submit_task/send-task-for-review
    And end-fact status(task=ORBIT_sh0040_anim, status=pending_review)
