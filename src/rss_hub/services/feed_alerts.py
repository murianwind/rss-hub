"""피드 오류 시스템 알림: 피드 점검이 계속 실패하면 시스템 알림 웹훅으로 알린다.

- 한 번의 일시적인 실패까지 알리면 알림이 잦아지므로 연속 FAILURE_THRESHOLD회 실패부터 알린다.
- 알림에는 피드 이름, 연속 실패 횟수, 실패 이유만 넣고 피드 주소는 넣지 않는다.
- 알림 종류를 피드마다 따로 두므로 반복 여부는 피드마다 "같은 알림 반복 보내기" 설정을 따른다.
- 오류 알림을 보냈던 피드가 다시 정상이 되면 한 번 알린다(보내지 못했으면 다음 성공 때 다시 시도).
"""

from rss_hub.domain.alert_kinds import FEED_ERROR_PREFIX, FEED_RECOVERED_PREFIX
from rss_hub.domain.discovery import describe_fetch_failure
from rss_hub.services.alerts import AlertService
from rss_hub.storage.feeds import Feed

FAILURE_THRESHOLD = 3  # 이 횟수만큼 연속으로 실패하면 알린다


def _failure_kind(feed_id: int) -> str:
    return f"{FEED_ERROR_PREFIX}{feed_id}"


def _recovery_kind(feed_id: int) -> str:
    return f"{FEED_RECOVERED_PREFIX}{feed_id}"


class FeedAlerts:
    def __init__(self, alerts: AlertService) -> None:
        self._alerts = alerts

    def failed(self, feed: Feed, reason: str) -> None:
        """feed는 이번 점검 전의 상태다. 이번 실패를 더한 연속 실패 횟수로 판단한다."""
        failures = feed.fail_count + 1
        if failures < FAILURE_THRESHOLD:
            return
        self._alerts.notify(
            _failure_kind(feed.id),
            f"피드 오류: '{feed.name}' 점검이 연속 {failures}회 실패했습니다. "
            f"이유: {describe_fetch_failure(reason)}. 피드 관리 화면에서 확인하세요.",
        )

    def recovered(self, feed: Feed) -> None:
        """오류를 알린 뒤 아직 복구를 알리지 못했으면 알린다.

        연속 실패 횟수는 보지 않는다. 주소를 바꾸면 횟수가 0으로 돌아가고,
        복구 알림 전송이 실패한 뒤의 다음 성공도 횟수가 0이기 때문이다.
        알림 기록의 시각만으로 판단하므로 반복 제한도 건너뛴다.
        """
        failure_sent = self._alerts.last_sent(_failure_kind(feed.id))
        if failure_sent is None:
            return
        recovery_sent = self._alerts.last_sent(_recovery_kind(feed.id))
        if recovery_sent is not None and recovery_sent >= failure_sent:
            return
        self._alerts.notify(
            _recovery_kind(feed.id),
            f"피드 복구: '{feed.name}' 점검이 다시 정상입니다.",
            always=True,
        )
