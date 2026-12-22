"""피드마다 따로 세는 시스템 알림 종류. 알림 기록(alert_log)의 kind 앞부분이다.

종류에 피드 번호가 들어가므로, 백업을 복원해 피드 번호가 바뀔 수 있을 때는 이 기록을 함께 지운다.
"""

FEED_ERROR_PREFIX = "feed_error:"
FEED_RECOVERED_PREFIX = "feed_recovered:"
FEED_ALERT_PREFIXES = (FEED_ERROR_PREFIX, FEED_RECOVERED_PREFIX)
