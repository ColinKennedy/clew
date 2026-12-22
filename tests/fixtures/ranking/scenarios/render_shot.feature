Feature: Render a shot

  Scenario: Render a shot on the farm

    # step: open-render
    Given a shot is selected
    When the user opens the render panel of the shot

    # step: set-frames
    When the user enters the frame range to render
      """
      Leave it empty to render the whole shot.
      """

    # step: submit-render
    When the user clicks submit render
    Then the user looks at the job monitor
      """
      The render job appears at the top as queued.
      """

    # step: wait-render
    Then the user looks at the render job row in the job monitor
      """
      Rendering can take a while; keep working and come back later.
      """
    And the job "render" finished
