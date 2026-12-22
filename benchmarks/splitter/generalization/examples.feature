Feature: Plain examples for the generalization study

  Scenario: Read and act on one record
    # step: play-preview
    # example: play the selected version
    # example: watch the selected version
    # example: play the latest take
    # example: watch the preview
    # example: start playback
    When the user plays the selected version

    # step: open-latest
    # example: open the newest version
    # example: bring up the newest version
    # example: open the most recent take
    When the user opens the latest version

    # step: read-version-notes
    # example: read the review notes
    # example: show the review notes
    # example: read the comments on this version
    Then the user looks at the notes for the selected version

    # step: read-status
    # example: display the status badge
    # example: show the status badge
    # example: display the review status
    Then the user looks at the status badge

    # step: check-review
    # example: check the job monitor
    # example: show the job monitor
    # example: check the review result
    Then the user looks at the job monitor

    # step: inspect-failed-review
    # example: show the failed review job
    Then the user looks at the failed review job

    # step: choose-animation-task
    # example: choose the animation task
    When the user selects the animation task

    # step: pick-task
    # example: select task <task>
    When the user selects task "<task>"

    # step: pick-project
    # example: select project <project>
    # example: open project <project>
    # example: select the <project> project
    When the user picks "<project>" in the project picker

    # step: pick-shot
    # example: open shot <shot>
    # example: pull up shot <shot>
    # example: open <shot>
    # example: go to shot <shot>
    When the user clicks shot "<shot>" in the shot list
