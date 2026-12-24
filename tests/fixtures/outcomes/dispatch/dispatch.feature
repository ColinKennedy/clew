Feature: Dispatch
  Scenario Outline: Manage the selected parcel
    # step: select
    # example: open parcel <parcel>
    # example: select parcel <parcel>
    # example(ko): 택배 <parcel> 열어줘
    # example(ko): <parcel> 택배 선택해줘
    When the user selects parcel "<parcel>"
    Then parcel "<parcel>" is selected

    # step: hold
    # example: place the parcel on hold
    # example: set the parcel to on hold
    # example: hold the parcel
    # example(ko): 택배 보류해줘
    # example(ko): 택배를 보류 상태로 바꿔줘
    # example(ko): 이 택배 보류로 설정해줘
    Given parcel "<parcel>" is selected
    When the user places the parcel on hold
    Then the status of parcel "<parcel>" is "on_hold"

    # step: release
    # example: mark the parcel ready for pickup
    # example: set the parcel to ready for pickup
    # example: make the parcel ready for pickup
    # example(ko): 택배 수령 가능으로 표시해줘
    # example(ko): 택배를 수령 가능 상태로 바꿔줘
    # example(ko): 이 택배 찾아갈 수 있게 해줘
    Given parcel "<parcel>" is selected
    When the user marks the parcel ready for pickup
    Then the status of parcel "<parcel>" is "ready_for_pickup"

    # step: locker
    # example: check the locker number
    # example: show the locker number of this parcel
    # example(ko): 보관함 번호 확인해줘
    # example(ko): 이 택배 보관함 번호 보여줘
    Given parcel "<parcel>" is selected
    Then the user looks at the locker number of this parcel

    Examples:
      | parcel |
      | P99    |
