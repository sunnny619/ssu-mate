# 구조화 평가 리포트 (v1, 2026-12-01)

- 모델: gemini-3.5-flash-lite
- 활동: 정답 137건 중 DB 현재 문서와 맞춘 130건 (구조화됨 130건), DB 현재 활동 130건

## 요약

| 항목 | 값 | 목표 |
|---|---|---|
| 분야 집합 일치율 | 86.9% | 90% 이상 (미달) |
| 활동 유형 정확도 | 95.4% | |
| 역할 F1 (P / R) | 31.7% (69.7% / 20.5%) | |
| 창업 신호 정밀도 / 재현율 | 70.8% / 100.0% (TP 17, FP 7, FN 0) | |
| hard negative 오탐 | 1 / 5 | 0건 (미달) |
| 애로사항 분류 정확도 (회의록) | 95.2% (짝 21건, 재현율 91.3%, 정밀도 87.5%) | |
| 애로사항 분류 정확도 (만족도) | 86.2% (짝 29건, 재현율 100.0%, 정밀도 100.0%) | |
| 애로사항 분류 정확도 (메모) | 100.0% (짝 7건, 재현율 100.0%, 정밀도 100.0%) | |
| 인용 유효율 | 100.0% (219/219) | 100% |
| 대상별 마지막 상태 (llm_runs) | ok 205 | |
| 토큰 (입력 / 출력, 호출 68회) | 126,517 / 15,226 | |
| 소요 시간 (첫 호출 기록 ~ 마지막 기록) | 7분 38초 | |
| 만족도 애로사항 중 문서 수집 월로 채운 건수 | 0 | (사업이 연결 안 됨) |

## 분야별 정밀도, 재현율

| 분야 | TP | FP | FN | 정밀도 | 재현율 |
|---|---|---|---|---|---|
| ai | 47 | 0 | 1 | 100.0% | 97.9% |
| web_app | 25 | 1 | 8 | 96.2% | 75.8% |
| design | 17 | 0 | 0 | 100.0% | 100.0% |
| startup | 16 | 3 | 3 | 84.2% | 84.2% |
| hardware | 0 | 0 | 0 | - | - |
| security | 21 | 0 | 1 | 100.0% | 95.5% |
| academic_etc | 0 | 4 | 0 | 0.0% | - |
| non_tech | 0 | 0 | 0 | - | - |

## 분야 틀린 사례 (목표 미달) (17건)

- club_union/activity_reports/codeitda_2026-10.pdf p4 '교내 해커톤 '잇다톤' 운영': 정답 ['ai', 'web_app'] / 결과 ['ai', 'startup']
- club_union/activity_reports/growup_2026-04.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 ['startup', 'web_app'] / 결과 ['startup']
- club_union/activity_reports/growup_2026-05.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 ['startup', 'web_app'] / 결과 ['startup']
- club_union/activity_reports/growup_2026-06.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 ['startup', 'web_app'] / 결과 []
- club_union/activity_reports/growup_2026-07.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 ['startup', 'web_app'] / 결과 ['startup']
- club_union/activity_reports/growup_2026-08.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 ['startup', 'web_app'] / 결과 ['startup']
- club_union/activity_reports/growup_2026-09.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 ['startup', 'web_app'] / 결과 ['web_app']
- club_union/activity_reports/growup_2026-10.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 ['ai', 'startup', 'web_app'] / 결과 ['ai', 'web_app']
- club_union/activity_reports/growup_2026-11.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 ['ai', 'startup', 'web_app'] / 결과 ['startup']
- club_union/activity_reports/lockpick_2026-06.pdf p1 '모의해킹 실습 서버 구축': 정답 ['security'] / 결과 []
- club_union/activity_reports/neuron_2026-10.pdf p1 '수강도우미 챗봇 프로젝트': 정답 ['ai', 'web_app'] / 결과 ['ai', 'startup', 'web_app']
- club_union/activity_reports/neuron_2026-10.pdf p2 'LLM 논문 리딩 세미나 1회차': 정답 ['ai'] / 결과 ['academic_etc', 'ai']
- club_union/activity_reports/neuron_2026-10.pdf p3 'LLM 논문 리딩 세미나 2회차': 정답 ['ai'] / 결과 ['academic_etc', 'ai']
- club_union/activity_reports/neuron_2026-10.pdf p4 'LLM 논문 리딩 세미나 3회차': 정답 ['ai'] / 결과 ['academic_etc', 'ai']
- club_union/activity_reports/neuron_2026-10.pdf p6 'LLM 논문 리딩 세미나 4회차': 정답 ['ai'] / 결과 ['academic_etc', 'ai']
- club_union/activity_reports/neuron_2026-11.pdf p1 '수강도우미 챗봇 프로젝트': 정답 ['ai', 'web_app'] / 결과 ['ai', 'startup']
- club_union/activity_reports/pixel_2026-06.pdf p1 '교내 앱 리디자인 공모전 참가': 정답 ['design'] / 결과 ['design', 'web_app']

## hard negative 오탐 (목표 미달) (1건)

- club_union/activity_reports/pixel_2026-11.pdf p2 '정기 전시회 '픽셀展'': 붙인 신호 ['real_users'] (외주 문의는 창업 신호 아님 (hard negative))

## 활동 유형 틀린 사례 (6건)

- club_union/activity_reports/growup_2026-06.pdf p1 '전공서적 중고거래 플랫폼 '책다리'': 정답 project / 결과 other
- club_union/activity_reports/growup_2026-10.pdf p2 '창업지원단 멘토링 참여': 정답 event / 결과 study
- club_union/activity_reports/lockpick_2026-06.pdf p1 '모의해킹 실습 서버 구축': 정답 project / 결과 other
- club_union/activity_reports/neuron_2026-11.pdf p1 '수강도우미 챗봇 프로젝트': 정답 project / 결과 competition
- club_union/activity_reports/pixel_2026-04.pdf p2 '포트폴리오 크리틱': 정답 study / 결과 event
- club_union/activity_reports/pixel_2026-11.pdf p1 '생성형 AI 디자인 스터디': 정답 study / 결과 project

## 창업 신호 오탐 (정답에 없음) (7건)

- club_union/activity_reports/growup_2026-04.pdf 1 real_users
- club_union/activity_reports/growup_2026-11.pdf 3 startup_competition
- club_union/activity_reports/neuron_2026-07.pdf 2 launch
- club_union/activity_reports/neuron_2026-09.pdf 1 launch
- club_union/activity_reports/neuron_2026-09.pdf 1 real_users
- club_union/activity_reports/pixel_2026-11.pdf 2 real_users
- club_union/meeting_minutes/neuron_2026-10-24.pdf  launch

## 애로사항 틀린 사례 (10건)

- [회의록] club_union/meeting_minutes/codeitda_2026-10-07.pdf 정답에 없음 (mentoring): 픽셀하우스에 해커톤 디자인 멘토 요청
- [회의록] club_union/meeting_minutes/growup_2026-09-16.pdf 정답에 없음 (people): 2학기 신입 부원 7명 선발, 개발 직군 지원자는 없음
- [회의록] club_union/meeting_minutes/growup_2026-09-16.pdf 정답에 없음 (mentoring): 창업지원단 멘토링 신청
- [회의록] club_union/meeting_minutes/pixel_2026-05-20.pdf 놓침 (people): 개발 동아리와 실제 서비스를 함께 만들 창구가 없음
- [회의록] club_union/meeting_minutes/pixel_2026-10-15.pdf 놓침 (people): 해커톤 멘토 활동 후 개발자와 정기적으로 협업하고 싶다는 부원이 많음
- [회의록] club_union/meeting_minutes/lockpick_2026-05-27.pdf 분류 틀림: 정답 tech / 결과 mentoring - 새 실습 서버 구축에 기술 조언을 받을 곳이 없음
- [만족도] A03 분류 틀림: 정답 other / 결과 admin - 심사 기준을 미리 알려 주면 준비하기 더 좋을 것 같습니다.
- [만족도] B11 분류 틀림: 정답 admin / 결과 funding - 지원금 지급 시점이 늦어 초기 활동에 쓰기 어려웠습니다.
- [만족도] C02 분류 틀림: 정답 other / 결과 mentoring - 1:1 상담 시간이 15분이라 짧았습니다.
- [만족도] C09 분류 틀림: 정답 promotion / 결과 admin - 신청 방법 안내가 늦게 올라왔습니다.
