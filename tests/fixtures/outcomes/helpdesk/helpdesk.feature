Feature: Helpdesk
  Scenario Outline: Manage the selected ticket
    # step: select
    # example: open ticket <ticket>
    # example: select ticket <ticket>
    # example: choose ticket <ticket>
    # example(ko): 티켓 <ticket> 열어줘
    # example(ko): <ticket> 티켓 선택해줘
    # example(ko): 티켓 <ticket> 골라줘
    When the user selects ticket "<ticket>"
    Then ticket "<ticket>" is selected

    # step: investigate
    # example: set the ticket to under investigation
    # example: move the ticket to under investigation
    # example: start investigating the ticket
    # example(ko): 티켓 조사 중으로 설정해줘
    # example(ko): 티켓을 조사 중으로 바꿔줘
    # example(ko): 이 티켓 조사 시작해줘
    Given ticket "<ticket>" is selected
    When the user sets the ticket to under investigation
    Then the status of ticket "<ticket>" is "under_investigation"

    # step: wait
    # example: mark the ticket waiting for customer
    # example: set the ticket to waiting for customer
    # example: move the ticket to waiting for customer
    # example(ko): 티켓 고객 대기로 표시해줘
    # example(ko): 티켓을 고객 대기 상태로 설정해줘
    # example(ko): 티켓을 고객 대기로 옮겨줘
    Given ticket "<ticket>" is selected
    When the user marks the ticket waiting for customer
    Then the status of ticket "<ticket>" is "waiting_for_customer"

    # step: assignee
    # example: show me the assignee
    # example: show the assignee of this ticket
    # example(ko): 담당자 보여줘
    # example(ko): 이 티켓 담당자가 누구야?
    Given ticket "<ticket>" is selected
    Then the user looks at the assignee of this ticket

    Examples:
      | ticket |
      | T99    |
