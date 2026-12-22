Feature: Check a review job

  Scenario: Submit a review job and check its result
    # step: submit-review
    # example: submit a review job for this shot
    # example: start a review job for this shot
    # example: start a review job for the current shot
    # example: start a review job
    # example: start a review run for this shot
    # example: run a review job on this shot
    # example: launch a review job for this shot
    # example: fire off a review job for this shot
    # example: kick off a review job for this shot
    # example: kick off a review for the current shot
    # example: queue up a review job
    # example: queue up a review job for the shot I'm on
    Given a shot is selected
    When the user submits a review job

    # step: check-review
    # example: check the job monitor
    # example: show the job monitor
    # example: check the review result
    # example: check the review job status
    # example: how's the review job going
    # example: is the job done yet
    # example: is the job finished
    # example: did the review job finish
    # example: did the review job pass
    # example: has the review run passed
    Given the job "current" finished
    Then the user looks at the job monitor
      """
      The job row shows whether the check passed.
      """
