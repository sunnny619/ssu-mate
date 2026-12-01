"""문서 적재 (파서 출력 → DB). LLM 은 쓰지 않는다: LLM 이 채우는 칸은 NULL 로 둔다.

    python -m ingest seed-orgs <labels.json>
    python -m ingest files <폴더 또는 파일> [--manifest manifest.csv] [--org 동아리명] ...
    python -m ingest staff-notes <staff_notes.csv>

문서 1건 = 트랜잭션 1개. 한 문서가 실패해도 나머지는 계속한다.
"""
