"""정해진 목록 (CLAUDE.md 원칙 4).

분야(topics)와 활동 유형(activity_types)은 DB 테이블에서 읽는다.
역할, 창업 신호, 애로사항은 DB CHECK 제약에 박혀 있으므로 같은 값을 상수로 둔다
(tests/test_structuring.py 가 DB CHECK 정의와 같은지 확인한다).
"""
ROLES = ["기획", "디자인", "개발", "데이터", "마케팅", "운영"]                 # 03: activities_roles_vocab
SIGNALS = ["launch", "real_users", "revenue_model", "startup_competition", "business_entity"]   # 04: startup_signals
PAIN_CATEGORIES = ["people", "space", "funding", "mentoring", "tech", "promotion", "admin", "other"]  # 04: pain_points
MEETING_SECTIONS = {"보고안건": "agenda_report", "단위보고": "agenda_unit",
                    "논의안건": "agenda_discussion", "기타안건": "agenda_other", "일정공유": "schedule_body"}


def load_taxonomy(conn) -> dict:
    topics = conn.execute("SELECT code, name, coalesce(description, '') FROM topics ORDER BY id").fetchall()
    types = conn.execute("SELECT code, name, coalesce(description, '') FROM activity_types ORDER BY code").fetchall()
    return {"topics": topics, "activity_types": types,
            "topic_ids": dict(conn.execute("SELECT code, id FROM topics").fetchall())}
