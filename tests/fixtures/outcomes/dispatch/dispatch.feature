Feature: Dispatch
  Scenario Outline: Manage the selected parcel
    # step: select
    # example: open parcel <parcel>
    # example: select parcel <parcel>
    When the user selects parcel "<parcel>"
    Then parcel "<parcel>" is selected

    # step: hold
    # example: place the parcel on hold
    # example: set the parcel to on hold
    # example: hold the parcel
    Given parcel "<parcel>" is selected
    When the user places the parcel on hold
    Then the status of parcel "<parcel>" is "on_hold"

    # step: release
    # example: mark the parcel ready for pickup
    # example: set the parcel to ready for pickup
    # example: make the parcel ready for pickup
    Given parcel "<parcel>" is selected
    When the user marks the parcel ready for pickup
    Then the status of parcel "<parcel>" is "ready_for_pickup"

    # step: locker
    # example: check the locker number
    # example: show the locker number of this parcel
    Given parcel "<parcel>" is selected
    Then the user looks at the locker number of this parcel

    Examples:
      | parcel |
      | P99    |
