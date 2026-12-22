Feature: Inspect a failed review job

  Scenario: Inspect a failed review job
    # step: simulate-review-failure
    # example: submit a simulated failing review job for this shot
    Given a shot is selected
    When the user submits a simulated failing review job

    # step: inspect-failed-review
    # example: show the failed review job
    Given the job "current" finished
    Then the user looks at the failed review job
