# 반복 실행 평가 (v1, 3회, 20261201T2047)

- 모델: gemini-3.5-flash-lite
- 회차: v1-v1-20261201T1917-r1, v1-v1-20261201T1917-r2, v1-v1-20261201T1917-r3
- 판단 기준: 분야 집합 일치율 3회 평균 90% 이상, hard negative 오탐 3회 모두 0건

## 정답: final

- 분야 일치율 평균 92.1%: 달성 / hard negative 회차별 [0, 0, 0]: 달성

| 지표 | 평균 (최소~최대) | r1 | r2 | r3 |
|---|---|---|---|---|
| 분야 집합 일치율 | 92.1% (91.5%~93.1%) | 93.1% | 91.5% | 91.5% |
| 활동 유형 정확도 | 96.7% (96.2%~96.9%) | 96.9% | 96.9% | 96.2% |
| 역할 F1 | 37.6% (35.7%~38.5%) | 38.5% | 38.5% | 35.7% |
| 창업 신호 정밀도 | 79.7% (77.3%~81.0%) | 77.3% | 81.0% | 81.0% |
| 창업 신호 재현율 | 100.0% | 100.0% | 100.0% | 100.0% |
| hard negative 오탐 | 0 | 0 | 0 | 0 |
| 애로사항 분류 정확도 (회의록) | 98.6% (95.7%~100.0%) | 95.7% | 100.0% | 100.0% |
| 애로사항 분류 정확도 (만족도) | 86.2% | 86.2% | 86.2% | 86.2% |
| 애로사항 분류 정확도 (메모) | 95.2% (85.7%~100.0%) | 100.0% | 100.0% | 85.7% |
| 애로사항 재현율 (회의록) | 95.8% | 95.8% | 95.8% | 95.8% |
| 애로사항 재현율 (만족도) | 100.0% | 100.0% | 100.0% | 100.0% |
| 애로사항 재현율 (메모) | 100.0% | 100.0% | 100.0% | 100.0% |
| 인용 유효율 | 100.0% | 100.0% | 100.0% | 100.0% |
| invalid | 0 | 0 | 0 | 0 |
| error | 0 | 0 | 0 | 0 |
| 틀린 사례: 분야 | 10 (9~11) | 9 | 11 | 11 |
| 틀린 사례: 활동 유형 | 4 (4~5) | 4 | 4 | 5 |
| 틀린 사례: 창업 신호 오탐 | 4 (4~5) | 5 | 4 | 4 |
| 틀린 사례: 창업 신호 놓침 | 0 | 0 | 0 | 0 |
| 틀린 사례: 애로사항 | 8 (7~9) | 8 | 7 | 9 |
| 입력 토큰 | 127,278 (126,517~128,800) | 126,517 | 126,517 | 128,800 |
| 출력 토큰 | 14,861 (14,595~15,020) | 14,967 | 15,020 | 14,595 |
| 호출 수 | 68 | 68 | 68 | 68 |
| 소요 시간(초) | 7분 20초 (7분 15초~7분 29초) | 7분 29초 | 7분 17초 | 7분 15초 |

## 회차마다 답이 달라진 사례 (39건)

| 필드 | 건수 |
|---|---|
| roles | 18 |
| signals | 3 |
| topics | 9 |
| type | 3 |
| 애로사항 분류 | 5 |
| 창업 신호 | 1 |

### roles (18건)

- 활동 club_union/activity_reports/codeitda_2026-03.pdf#1: r1 [] / r2 ['개발'] / r3 []
- 활동 club_union/activity_reports/codeitda_2026-10.pdf#3: r1 [] / r2 ['운영'] / r3 []
- 활동 club_union/activity_reports/codeitda_2026-10.pdf#4: r1 [] / r2 ['운영'] / r3 []
- 활동 club_union/activity_reports/codeitda_2026-10.pdf#5: r1 [] / r2 ['마케팅'] / r3 []
- 활동 club_union/activity_reports/growup_2026-07.pdf#1: r1 [] / r2 [] / r3 ['운영']
- 활동 club_union/activity_reports/growup_2026-09.pdf#2: r1 [] / r2 ['운영'] / r3 []
- 활동 club_union/activity_reports/growup_2026-09.pdf#3: r1 [] / r2 ['운영'] / r3 []
- 활동 club_union/activity_reports/growup_2026-11.pdf#1: r1 ['기획', '운영'] / r2 [] / r3 []
- 활동 club_union/activity_reports/growup_2026-11.pdf#2: r1 ['운영'] / r2 [] / r3 []
- 활동 club_union/activity_reports/growup_2026-11.pdf#3: r1 ['기획'] / r2 [] / r3 []
- 활동 club_union/activity_reports/neuron_2026-09.pdf#1: r1 ['개발', '디자인'] / r2 ['개발', '디자인'] / r3 ['개발']
- 활동 club_union/activity_reports/neuron_2026-09.pdf#2: r1 [] / r2 [] / r3 ['운영']
- 활동 club_union/activity_reports/neuron_2026-09.pdf#4: r1 [] / r2 ['운영'] / r3 ['운영']
- 활동 club_union/activity_reports/pixel_2026-03.pdf#1: r1 ['디자인'] / r2 [] / r3 []
- 활동 club_union/activity_reports/pixel_2026-03.pdf#2: r1 ['디자인'] / r2 [] / r3 []
- 활동 club_union/activity_reports/pixel_2026-03.pdf#3: r1 ['디자인'] / r2 [] / r3 []
- 활동 club_union/activity_reports/pixel_2026-03.pdf#5: r1 ['디자인'] / r2 [] / r3 []
- 활동 club_union/activity_reports/pixel_2026-10.pdf#4: r1 [] / r2 ['운영'] / r3 []

### signals (3건)

- 활동 club_union/activity_reports/growup_2026-08.pdf#2: r1 ['startup_competition'] / r2 [] / r3 ['startup_competition']
- 활동 club_union/activity_reports/growup_2026-11.pdf#3: r1 ['launch'] / r2 ['startup_competition'] / r3 ['startup_competition']
- 활동 club_union/activity_reports/neuron_2026-09.pdf#1: r1 ['launch', 'real_users'] / r2 ['launch', 'real_users'] / r3 []

### topics (9건)

- 활동 club_union/activity_reports/codeitda_2026-10.pdf#2: r1 ['web_app'] / r2 [] / r3 ['web_app']
- 활동 club_union/activity_reports/codeitda_2026-10.pdf#4: r1 ['ai', 'startup'] / r2 ['ai'] / r3 ['ai', 'startup']
- 활동 club_union/activity_reports/codeitda_2026-11.pdf#1: r1 ['ai', 'web_app'] / r2 ['ai', 'web_app'] / r3 ['web_app']
- 활동 club_union/activity_reports/growup_2026-06.pdf#1: r1 ['startup'] / r2 [] / r3 []
- 활동 club_union/activity_reports/growup_2026-08.pdf#1: r1 ['startup'] / r2 ['startup', 'web_app'] / r3 ['startup', 'web_app']
- 활동 club_union/activity_reports/growup_2026-10.pdf#1: r1 ['ai', 'startup', 'web_app'] / r2 ['ai', 'startup'] / r3 ['ai', 'web_app']
- 활동 club_union/activity_reports/neuron_2026-09.pdf#2: r1 ['ai'] / r2 ['ai'] / r3 ['ai', 'non_tech']
- 활동 club_union/activity_reports/neuron_2026-10.pdf#1: r1 ['ai', 'startup'] / r2 ['ai', 'startup', 'web_app'] / r3 ['ai', 'startup', 'web_app']
- 활동 club_union/activity_reports/pixel_2026-06.pdf#1: r1 ['design'] / r2 ['design', 'web_app'] / r3 ['design']

### type (3건)

- 활동 club_union/activity_reports/growup_2026-06.pdf#1: r1 project / r2 other / r3 other
- 활동 club_union/activity_reports/growup_2026-08.pdf#2: r1 competition / r2 event / r3 competition
- 활동 club_union/activity_reports/growup_2026-10.pdf#2: r1 meeting / r2 meeting / r3 study

### 애로사항 분류 (5건)

- 회의 club_union/meeting_minutes/codeitda_2026-10-07.pdf: r1 ['funding', 'mentoring', 'tech'] / r2 ['funding', 'funding', 'mentoring'] / r3 ['funding', 'funding', 'mentoring']
- 회의 club_union/meeting_minutes/lockpick_2026-09-16.pdf: r1 ['funding', 'mentoring'] / r2 ['funding', 'mentoring', 'promotion'] / r3 ['funding', 'mentoring', 'promotion']
- 만족도 A13: r1 ['people', 'tech'] / r2 ['people'] / r3 ['people', 'tech']
- 만족도 C09: r1 ['promotion'] / r2 ['admin'] / r3 ['promotion']
- 메모 M08: r1 ['admin'] / r2 ['admin'] / r3 ['other']

### 창업 신호 (1건)

- 회의 club_union/meeting_minutes/growup_2026-11-18.pdf: r1 ['business_entity', 'real_users'] / r2 ['business_entity', 'real_users'] / r3 ['business_entity', 'real_users', 'revenue_model']
