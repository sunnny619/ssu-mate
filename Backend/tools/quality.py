"""리포트 머리말에 싣는 품질 수치. 코드로 다시 계산하지 않고 측정한 값을 출처와 함께 둔다."""

# 분류 정확도: 분야 집합 일치율, 프롬프트 v1, 같은 설정 3회 평균 (최소 91.5%, 최대 93.1%), 가상 데이터 정답 기준
# 출처: Backend/structuring/reports/v1_v1_repeat3_20261201.md
CLASSIFICATION = {"value": 0.921, "min": 0.915, "max": 0.931, "metric": "분야 집합 일치율", "prompt": "v1", "runs": 3,
                  "source": "structuring/reports/v1_v1_repeat3_20261201.md"}

# 묶기 재현율: 같은 프로젝트여야 할 페이지 쌍 중 맞게 묶은 비율, 잘못 묶은 쌍 0 (group-projects, rules-v2)
# 출처: python -m structuring group-projects (2026-12-01, 가상 데이터 정답 14개 프로젝트 기준)
GROUPING = {"recall": 0.712, "wrong_pairs": 0, "version": "rules-v2", "source": "python -m structuring group-projects"}

CAUTION = ("활동 수는 같은 프로젝트의 페이지를 하나로 묶은 추정치입니다. 묶기 재현율이 "
           f"{GROUPING['recall'] * 100:.1f}% 라서 실제보다 많게 나올 수 있습니다. 주 지표는 활동 동아리 수입니다.")
