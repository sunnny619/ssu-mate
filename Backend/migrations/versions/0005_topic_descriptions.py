"""topics 설명 수정: web_app, startup (정답과 설계 의도에 맞춤)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-01

LLM 분류 프롬프트에 그대로 들어가는 분류 기준이라, 문구가 곧 분류 결과를 바꾼다.
  - web_app: '실제로 만들거나 배포' 만 적혀 있어 웹·앱 개발을 배우는 스터디가 빠질 수 있었다 → 배우는 활동 포함
  - startup: '창업 경진대회·해커톤 참가' 가 창업과 무관한 해커톤까지 포함하는 것처럼 읽혔다 → '창업 해커톤'
설명이 바뀌면 structuring 의 입력 해시가 달라져 다음 실행에서 해당 대상이 다시 처리된다.
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

DOT = "\u00b7"   # 가운뎃점
WEB_APP_OLD = "웹사이트, 모바일 앱, 서비스를 실제로 만들거나 배포하는 활동. 기획만 하고 구현하지 않은 경우는 제외"
WEB_APP_NEW = "웹" + DOT + "앱 개발을 배우거나 만들거나 배포하는 활동. 기획만 하고 구현을 다루지 않은 경우는 제외"
STARTUP_OLD = "창업 아이템 발굴, 사업계획서 작성, 창업 경진대회" + DOT + "해커톤 참가, 실제 사업자 운영"
STARTUP_NEW = "창업 아이템 발굴, 사업계획서 작성, 창업 경진대회" + DOT + "창업 해커톤 참가, 실제 사업자 운영"


def _set(code, text):
    op.get_bind().exec_driver_sql("UPDATE topics SET description = %(d)s WHERE code = %(c)s", {"d": text, "c": code})


def upgrade() -> None:
    _set("web_app", WEB_APP_NEW)
    _set("startup", STARTUP_NEW)


def downgrade() -> None:
    _set("web_app", WEB_APP_OLD)
    _set("startup", STARTUP_OLD)
