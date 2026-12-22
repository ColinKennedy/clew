Feature: Helpdesk
  Scenario Outline: Manage the selected ticket
    # step: select
    # example: open ticket <ticket>
    # example: select ticket <ticket>
    # example: choose ticket <ticket>
    When the user selects ticket "<ticket>"
    Then ticket "<ticket>" is selected

    # step: investigate
    # example: set the ticket to under investigation
    # example: move the ticket to under investigation
    # example: start investigating the ticket
    Given ticket "<ticket>" is selected
    When the user sets the ticket to under investigation
    Then the status of ticket "<ticket>" is "under_investigation"

    # step: wait
    # example: mark the ticket waiting for customer
    # example: set the ticket to waiting for customer
    # example: move the ticket to waiting for customer
    Given ticket "<ticket>" is selected
    When the user marks the ticket waiting for customer
    Then the status of ticket "<ticket>" is "waiting_for_customer"

    # step: assignee
    # example: show me the assignee
    # example: show the assignee of this ticket
    Given ticket "<ticket>" is selected
    Then the user looks at the assignee of this ticket

    Examples:
      | ticket |
      | T99    |
