Feature: Submit an animation task for review

  Scenario: Submit an animation task for review
    # step: choose-animation-task
    # example: select the animation task
    # example: choose the animation task
    # example: pick the animation task
    Given shot "sh0040" is selected
    When the user selects the animation task
    Then task "ORBIT_sh0040_anim" is selected

    # step: send-task-for-review
    # example: send it for review
    # example: set the task to pending review
    # example: flip the task status to pending review
    # example: move ORBIT_sh0040_anim to pending review
    # example: put task ORBIT_sh0040_anim into pending review
    # example: change task ORBIT_sh0040_anim to pending review
    Given task "ORBIT_sh0040_anim" is selected
    When the user sets the task status to pending review
    Then the status of task "ORBIT_sh0040_anim" is "pending_review"
