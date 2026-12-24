Feature: Newsroom
  Scenario Outline: Manage the selected story
    # step: select
    # example: open story <story>
    # example: select story <story>
    # example(ko): <story> 기사 열어줘
    # example(ko): 기사 <story> 선택해줘
    When the user selects story "<story>"
    Then story "<story>" is selected

    # step: route
    # example: send the story to copy edit
    # example: move the story to copy edit
    # example: set the story to copy edit
    # example(ko): 기사 교열로 보내줘
    # example(ko): 기사를 교열 단계로 옮겨줘
    # example(ko): 이 기사 교열로 설정해줘
    Given story "<story>" is selected
    When the user sends the story to copy edit
    Then the stage of story "<story>" is "copy_edit"

    # step: clear
    # example: mark the story ready for print
    # example: set the story to ready for print
    # example: clear the story for printing
    # example(ko): 기사 인쇄 준비 완료로 표시해줘
    # example(ko): 기사를 인쇄 준비 완료로 바꿔줘
    # example(ko): 기사 인쇄 승인해줘
    Given story "<story>" is selected
    When the user marks the story ready for print
    Then the stage of story "<story>" is "ready_for_print"

    # step: deadline
    # example: show me the deadline
    # example: read the deadline of this story
    # example(ko): 마감 시간 보여줘
    # example(ko): 이 기사 마감이 언제야?
    Given story "<story>" is selected
    Then the user looks at the deadline of this story

    Examples:
      | story |
      | S99   |
