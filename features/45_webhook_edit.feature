@settings
Feature: 웹훅 수정: 등록한 웹훅의 이름과 주소를 바꾼다
  Discord 화면의 웹훅 줄마다 시험, 삭제 옆에 수정이 있다. 수정하면 같은 웹훅(같은 번호)이 바뀌므로
  기본, 시스템 알림 역할과 피드, 카테고리, 주제에 지정한 연결이 그대로 유지된다.
  저장한 주소는 다시 보여 주지 않으므로 주소 칸은 비어 있고, 비워 두면 지금 주소를 그대로 쓴다.

  Background:
    Given 서비스가 시작되어 있다
    And 웹훅 "dev"와 "OTT"가 등록되어 있고 "dev"가 시스템 알림 웹훅으로 지정되어 있다

  @WHE-01
  Scenario: 이름과 주소를 함께 바꾸면 같은 웹훅이 바뀌고 역할 지정이 유지된다
    When 웹훅 "dev"를 이름 "운영", 주소 "https://discord.com/api/webhooks/9/NEWTOKEN"으로 수정한다
    Then 웹훅 목록은 "운영, OTT"이다
    And 시스템 알림 웹훅은 "운영"이다
    And 웹훅 "운영"의 주소는 "https://discord.com/api/webhooks/9/NEWTOKEN"이다
    And 변경 이력에 "웹훅 'dev' 수정됨: 이름 '운영', 주소 바뀜"이 남는다

  @WHE-02
  Scenario: 주소 칸을 비워 두면 지금 주소를 그대로 쓴다
    When 웹훅 "dev"를 이름 "운영", 주소 ""으로 수정한다
    Then 웹훅 목록은 "운영, OTT"이다
    And 웹훅 "운영"의 주소는 처음 등록한 주소 그대로이다

  @WHE-03
  Scenario: 이름을 그대로 두고 주소만 바꿔도 같은 이름 오류가 나지 않는다
    When 웹훅 "dev"를 이름 "dev", 주소 "https://discord.com/api/webhooks/9/NEWTOKEN"으로 수정한다
    Then 웹훅 목록은 "dev, OTT"이다
    And 웹훅 "dev"의 주소는 "https://discord.com/api/webhooks/9/NEWTOKEN"이다

  @WHE-04
  Scenario Outline: 수정도 추가할 때와 같은 검사를 하고 틀리면 아무것도 바꾸지 않는다
    When 웹훅 "dev"를 이름 "<이름>", 주소 "<주소>"으로 수정한다
    Then 응답은 400이고 "<오류>" 안내가 있다
    And 웹훅 목록은 "dev, OTT"이다
    And 웹훅 "dev"의 주소는 처음 등록한 주소 그대로이다

    Examples:
      | 이름 | 주소                                        | 오류                     |
      |      |                                             | 이름이 필요함            |
      | OTT  |                                             | 같은 이름의 웹훅이 이미 있음 |
      | dev  | https://evil.example.com/api/webhooks/1/a   | Discord 웹훅 주소가 아님 |
      | 운영 | https://evil.example.com/api/webhooks/1/a   | Discord 웹훅 주소가 아님 |

  @WHE-05
  Scenario: 수정 양식은 지금 이름을 채워 보여 주고 저장한 주소는 보여 주지 않는다
    When Discord 화면에서 웹훅 "dev"의 수정을 누른다
    Then 웹훅마다 한 줄에 이름과 시험, 수정, 삭제가 있다
    And 웹훅 "dev"의 수정 양식에는 이름 "dev"가 채워져 있고 주소 칸은 비어 있다
    And 주소 칸에는 비워 두면 지금 주소를 그대로 쓴다는 안내가 있다
    And 저장한 웹훅 주소는 화면 어디에도 없다

  @WHE-06
  Scenario: 없는 웹훅을 수정하면 찾을 수 없다고 알려 준다
    When 없는 웹훅을 이름 "새 이름", 주소 ""으로 수정한다
    Then 응답은 404이고 "웹훅을 찾을 수 없습니다" 안내가 있다
    And 웹훅 목록은 "dev, OTT"이다

  @WHE-07
  Scenario: 이름도 주소도 바꾸지 않고 저장하면 변경 이력을 남기지 않는다
    When 웹훅 "dev"를 이름 "dev", 주소 ""으로 수정한다
    Then 웹훅 목록은 "dev, OTT"이다
    And 웹훅 "dev"의 주소는 처음 등록한 주소 그대로이다
    And 변경 이력에 웹훅 수정은 남지 않는다

  @WHE-08
  Scenario: 지금과 같은 주소를 다시 넣고 저장하면 변경 이력을 남기지 않는다
    When 웹훅 "dev"를 이름 "dev", 주소 "https://discord.com/api/webhooks/1/DEVTOKEN"으로 수정한다
    Then 웹훅 목록은 "dev, OTT"이다
    And 변경 이력에 웹훅 수정은 남지 않는다

  @WHE-09
  Scenario: 웹훅 주소와 OpenRouter 키 칸은 비밀번호 칸으로 잡히지 않으면서 화면에서는 가려진다
    # 비밀번호 칸(type="password")이면 브라우저가 로그인 양식으로 보고 이름 칸까지 자동 완성하려 한다.
    When Discord 화면에서 웹훅 "dev"의 수정을 누른다
    Then 웹훅 등록, 웹훅 수정, OpenRouter 키 칸은 비밀번호 칸이 아니고 가려진 글자 칸이다
