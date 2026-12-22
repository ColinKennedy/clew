Feature: Information and playback on a home display

  Scenario: Listen
    # step: play_music
    # example: play music
    # example: play some music
    # example: put on some music
    # example: play a song
    # example: play my music
    When the user plays music

    # step: play_radio
    # example: play the radio
    # example: turn on the radio
    # example: play radio
    # example: play a radio station
    When the user plays the radio

    # step: play_podcasts
    # example: play a podcast
    # example: start a podcast
    # example: play my podcast
    # example: play the latest podcast
    When the user plays a podcast

    # step: play_audiobook
    # example: play an audiobook
    # example: read an audiobook
    # example: play my audio book
    # example: play my book
    When the user plays an audiobook

  Scenario: Read
    # step: alarm_query
    # example: show my alarms
    # example: check my alarms
    # example: show my next alarm
    # example: show the alarm
    Then the user looks at my alarms

    # step: calendar_query
    # example: show my calendar
    # example: check my calendar
    # example: show my schedule
    # example: show my agenda
    # example: show my appointments
    Then the user looks at my calendar

    # step: datetime_query
    # example: tell me the time
    # example: show the time
    # example: show the date
    # example: show the current time
    # example: show today's date
    Then the user looks at the time

    # step: email_query
    # example: check my email
    # example: read my email
    # example: check my emails
    # example: show my inbox
    # example: show my new emails
    Then the user looks at my inbox

    # step: lists_query
    # example: show my lists
    # example: read my lists
    # example: show my shopping list
    # example: show my to do list
    # example: show my list
    Then the user looks at my lists

    # step: news_query
    # example: show the news
    # example: read the news
    # example: show the latest news
    # example: show the headlines
    # example: show today's news
    Then the user looks at the news

    # step: weather_query
    # example: show the weather
    # example: check the weather
    # example: show the forecast
    # example: show today's weather
    # example: show the weather today
    Then the user looks at the weather
