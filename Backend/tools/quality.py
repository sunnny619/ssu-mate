"""리포트 머리말에 싣는 품질 수치. 코드로 다시 계산하지 않고 측정한 값을 출처와 함께 둔다.

수치는 해석(프롬프트) 버전마다 다르므로 버전으로 찾는다. 리포트는 DB 의 해석이 한 버전일 때만 그 버전의 수치를 싣는다.
"""

# 분류 정확도: 분야 집합 일치율, 같은 설정으로 3번 처리한 평균 (가상 데이터 정답 기준, 정답은 business_entity 정의 확정본)
CLASSIFICATION = {
    "v1": {"value": 0.921, "min": 0.915, "max": 0.931, "metric": "분야 집합 일치율", "runs": 3,
           "model": "gemini-3.5-flash-lite", "source": "structuring/reports/v1_v1final_repeat3_20261201.md"},
}

# 묶기 재현율: 같은 프로젝트여야 할 페이지 쌍 중 맞게 묶은 비율 (group-projects rules-v2, 가상 데이터 정답 14개 프로젝트).
# 묶기는 해석이 만든 title 로 하므로 버전마다 다르다. 측정: 해당 버전 결과로 python -m structuring group-projects
GROUPING = {
    "v1": {"recall": 0.682, "wrong_pairs": 0, "projects": 10, "version": "rules-v2",
           "source": "python -m structuring group-projects (프롬프트 v1 결과, 2026-12-01)"},
    "v2": {"recall": 0.712, "wrong_pairs": 0, "projects": 11, "version": "rules-v2",
           "source": "python -m structuring group-projects (프롬프트 v2 결과, 2026-12-01)"},
}


def classification(version):
    return CLASSIFICATION.get(version)


def grouping(version):
    return GROUPING.get(version)


def caution(recall) -> str:
    if recall is None:
        return "활동 수는 같은 프로젝트의 페이지를 하나로 묶은 추정치이고 이 버전의 묶기 재현율은 측정되지 않았습니다. 주 지표는 활동 동아리 수입니다."
    return ("활동 수는 같은 프로젝트의 페이지를 하나로 묶은 추정치입니다. 묶기 재현율이 "
            f"{recall * 100:.1f}% 라서 실제보다 많게 나올 수 있습니다. 주 지표는 활동 동아리 수입니다.")
