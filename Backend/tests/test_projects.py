"""group-projects 테스트: 꼬리 떼기, 일회성 유형 제외는 순수 함수, 재실행 멱등과 검수 보호는 임시 DB,
정답 대비 지표는 labels.json 의 LLM 정답 제목을 입력으로."""
import json
import os
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from conftest import db_unavailable
from ingest import config
from structuring import projects as P

BACKEND = Path(__file__).resolve().parents[1]
LABELS = BACKEND.parent / "data" / "fake" / "eval" / "labels.json"
TEST_DB = "ssumate_test_proj"


# ── 꼬리 떼기 ──
@pytest.mark.parametrize("title,expected", [
    ("React 스터디 3회차", "React 스터디"),
    ("딥러닝 기초 스터디 최종 회차 발표", "딥러닝 기초 스터디"),
    ("수강도우미 1차 버전 완성", "수강도우미"),
    ("리뷰 봇 2차 버전", "리뷰 봇"),
    ("웹 해킹 스터디 (4)", "웹 해킹 스터디"),
    ("LLM 논문 리딩 세미나 제2차", "LLM 논문 리딩 세미나"),
    ("Docker·배포 스터디 5주차", "Docker·배포 스터디"),
    ("린 스타트업 스터디 최종", "린 스타트업 스터디"),
    ("수강도우미 챗봇 프로젝트 시작", "수강도우미 챗봇"),
    ("Figma UI/UX 스터디", "Figma UI/UX 스터디"),          # 꼬리가 없으면 그대로
    ("3회차", "3회차"),                                       # 다 떼면 빈 이름이 되므로 남긴다
])
def test_strip_tail(title, expected):
    assert P.strip_tail(title) == expected


def test_core_name_key_ignores_spaces_and_punctuation():
    assert P.core_name("Docker·배포 스터디 3회차")[1] == P.core_name("docker 배포  스터디(2)")[1]


def test_core_name_falls_back_to_body_first_line():
    d, k = P.core_name("", "\n  React 스터디 4회차 진행함.\n둘째 줄")
    assert d.startswith("React 스터디") and k
    assert P.core_name("", "") == ("", "")


def pg(i, title, typ="study", month=(2030, 3), org=1, day=None, loc="", people="", body=""):
    return P.Page(id=i, org_id=org, month=date(*month, 1), type=typ, title=title, body=body,
                  date=date(*month, day) if day else None, location=loc, participants=people)


def test_same_core_name_groups_and_picks_common_title():
    pages = [pg(1, "React 스터디 1회차"), pg(2, "React 스터디 2회차"), pg(3, "React 스터디 3회차", month=(2030, 4))]
    groups, reviews = P.group_org(pages)
    assert len(groups) == 1 and groups[0].ids == [1, 2, 3] and groups[0].title == "React 스터디"
    assert not reviews


def test_one_off_types_are_never_grouped():
    pages = [pg(1, "운영진 정기회의", "meeting"), pg(2, "운영진 정기회의", "meeting"),
             pg(3, "해커톤 운영", "event"), pg(4, "해커톤 운영", "event"),
             pg(5, "CTF 참가", "competition"), pg(6, "CTF 참가", "competition"),
             pg(7, "홍보 게시글", "other"), pg(8, "홍보 게시글", "other")]
    assert P.group_org(pages) == ([], [])


def test_single_page_makes_no_project():
    assert P.group_org([pg(1, "혼자 한 프로젝트", "project")]) == ([], [])


def test_similar_names_merge_only_with_same_type():
    a = [pg(1, "교내 중고거래 앱 개발", "project"), pg(2, "교내 중고거래 앱 개발 2회차", "project")]
    b = pg(3, "교내 중고거래 앱 개발 기획", "project", month=(2030, 4))
    groups, _ = P.group_org(a + [b])
    assert len(groups) == 1 and groups[0].ids == [1, 2, 3]
    c = pg(3, "교내 중고거래 앱 개발 기획", "study", month=(2030, 4))
    groups, _ = P.group_org(a + [c])
    assert [g.ids for g in groups] == [[1, 2]]


def test_near_threshold_goes_to_review_not_linked(monkeypatch):
    monkeypatch.setattr(P, "USE_CONTAINS", False)
    # 비슷하지만 기준값에는 못 미치는 이름: 연결하지 않고 검수 목록으로
    pages = [pg(1, "수강도우미"), pg(2, "수강도우미 2회차"), pg(3, "수강도우미 시범 배포", month=(2030, 5))]
    groups, reviews = P.group_org(pages)
    assert [g.ids for g in groups] == [[1, 2]]
    assert len(reviews) == 1 and 3 in reviews[0].page_ids


def test_two_established_groups_in_same_month_are_not_merged():
    pages = [pg(1, "Docker 배포 스터디 1회차"), pg(2, "Docker 배포 스터디 2회차"),
             pg(3, "Docker 배포 스터디 심화 1회차"), pg(4, "Docker 배포 스터디 심화 2회차")]
    groups, reviews = P.group_org(pages, merge=0.7)
    assert sorted(g.ids for g in groups) == [[1, 2], [3, 4]]
    assert reviews and "같은 달" in reviews[0].reason


# ── 구조 단서 ──
def weekly(i, title, day, **kw):
    return pg(i, title, day=day, loc="공학관 세미나실", people="16명", **kw)


def test_weekly_same_place_links_odd_title_in_same_month():
    pages = [weekly(1, "CNN과 RNN 학습", 3), weekly(2, "딥러닝 스터디 2회차", 10), weekly(3, "딥러닝 스터디 3회차", 17)]
    groups, _ = P.group_org(pages)
    assert [g.ids for g in groups] == [[1, 2, 3]]
    assert any("weekly_same_place" in e["rules"] for e in groups[0].evidence)
    assert groups[0].evidence[0]["score"] >= P.LINK_SCORE


@pytest.mark.parametrize("odd", [
    dict(day=10, loc="다른 강의실", people="16명"),          # 장소가 다름
    dict(day=10, loc="공학관 세미나실", people="8명"),       # 인원이 다름
    dict(day=11, loc="공학관 세미나실", people="16명"),      # 7의 배수가 아닌 간격
])
def test_weekly_needs_same_place_people_and_7_day_gap(odd):
    pages = [weekly(1, "딥러닝 스터디 2회차", 3), weekly(2, "딥러닝 스터디 3회차", 17),
             pg(3, "전혀 다른 이름의 활동", **odd)]
    groups, _ = P.group_org(pages)
    assert [g.ids for g in groups] == [[1, 2]]


def test_weekly_cadence_does_not_cross_months():
    pages = [weekly(1, "딥러닝 스터디 2회차", 24), weekly(2, "딥러닝 스터디 3회차", 17),
             P.Page(id=3, org_id=1, month=date(2030, 4, 1), type="study", title="트랜스포머 공부",
                    date=date(2030, 4, 1), location="공학관 세미나실", participants="16명")]
    groups, _ = P.group_org(pages)
    assert [g.ids for g in groups] == [[1, 2]]


def test_quoted_name_links_across_adjacent_months_only():
    pages = [pg(1, "웹 서비스 \u2018모아\u2019 개발 착수", "project", month=(2030, 3)),
             pg(2, "\u2018모아\u2019 내부용 배포", "project", month=(2030, 6)),
             pg(3, "로그인 화면 구현 \"모아\"", "project", month=(2031, 3))]
    groups, _ = P.group_org(pages)
    assert [g.ids for g in groups] == [[1, 2]]       # 3 은 12개월 뒤라 잇지 않음
    assert "quoted_name" in groups[0].evidence[0]["rules"]


def test_latin_key_alone_is_not_enough_but_with_another_clue_it_is():
    a = pg(1, "React 기초 스터디 진행", day=4, loc="미래관", people="12명")
    b = pg(2, "Next.js 실습", month=(2030, 4), body="React 위에서 진행")
    assert P.group_org([a, b]) == ([], [])            # 영문 키만으로는 점수 부족 (2 < 3)
    c = pg(3, "React 스터디 2회차", day=11, loc="미래관", people="12명")
    groups, _ = P.group_org([a, c, b])
    assert sorted(g.ids for g in groups) == [[1, 2, 3]] or sorted(g.ids for g in groups) == [[1, 3]]


def test_established_groups_are_not_joined_by_clues_alone():
    pages = [weekly(1, "알파 모임 1회차", 3), weekly(2, "알파 모임 2회차", 10),
             weekly(3, "오메가 토론 1회차", 17), weekly(4, "오메가 토론 2회차", 24)]
    groups, reviews = P.group_org(pages)
    assert sorted(g.ids for g in groups) == [[1, 2], [3, 4]]
    assert reviews and "이름이 다른 두 묶음" in reviews[0].reason


def test_contains_rule_links_short_name_to_longer_name_same_type():
    pages = [pg(1, "수강도우미 1차 버전 완성", "project", month=(2030, 6)),
             pg(2, "수강도우미 시범 배포", "project", month=(2030, 10))]
    groups, _ = P.group_org(pages)
    assert [g.ids for g in groups] == [[1, 2]] and "core_contains" in groups[0].evidence[0]["rules"]
    assert P.group_org([pg(1, "수강도우미", "project"), pg(2, "수강도우미 시범 배포", "study", month=(2030, 10))]) == ([], [])


def test_groups_stay_within_org():
    pages = [pg(1, "React 스터디 1회차", org=1), pg(2, "React 스터디 2회차", org=2)]
    assert P.group_all(pages) == ([], [])


# ── 정답 대비 (labels.json 의 LLM 정답 제목을 입력으로) ──
def _label_pages():
    L = json.loads(LABELS.read_text(encoding="utf-8"))
    org_id = {o["key"]: i for i, o in enumerate(L["organizations"], 1)}
    pages, keys = [], {}
    for i, a in enumerate(L["activities"], 1):
        llm = a["llm"]
        pages.append(P.Page(id=i, org_id=org_id[a["org"]], month=date.fromisoformat(a["activity_month"]),
                            type=llm["activity_type"], title=llm["title_reference"], body=a["body"]))
        keys[i] = (a["doc"], a["page_no"])
    return pages, keys


# 이 지표 밑으로 떨어지면 규칙이 나빠진 것. 기준값을 바꿀 때 이 숫자도 함께 본다.
MIN_RECALL = 0.70
MAX_WRONG_PAIRS = 0


def _score(pages, keys, **kw):
    gold, n = P.gold_from_labels(LABELS)
    groups, _ = P.group_all(pages, **kw)
    member = {pid: i for i, g in enumerate(groups) for pid in g.ids}
    return P.score_grouping({keys[p.id]: member.get(p.id) for p in pages}, gold, n), n


def test_metrics_against_labels():
    pages, keys = _label_pages()
    sc, n = _score(pages, keys)
    assert n == 14
    assert sc["recall"] >= MIN_RECALL, sc
    assert sc["wrong_pairs"] <= MAX_WRONG_PAIRS, sc["wrong_examples"]
    assert sc["projects_made"] <= n          # 정답보다 더 쪼개 만들지는 않는다


def test_threshold_sweep_around_default():
    """기준값을 0.6~0.9 로 바꿔 보아도 잘못 묶은 쌍이 없고 재현율이 비슷하다 (그래서 0.75 로 둠)."""
    pages, keys = _label_pages()
    for m in (0.6, 0.7, 0.75, 0.8, 0.9):
        sc, _ = _score(pages, keys, merge=m, review=m - 0.15)
        assert sc["wrong_pairs"] == 0 and sc["recall"] >= MIN_RECALL, (m, sc)


# ── DB: 재실행 멱등, 검수 보호 ──
@pytest.fixture(scope="module")
def db_url():
    if not os.environ.get("DATABASE_URL"):
        config.load_env()
    if not os.environ.get("DATABASE_URL"):
        db_unavailable("DATABASE_URL 이 없음")
    base = urlsplit(config.database_url())
    admin = urlunsplit(base._replace(path="/postgres"))
    try:
        with psycopg.connect(admin, autocommit=True, connect_timeout=5) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
            c.execute(f'CREATE DATABASE "{TEST_DB}"')
    except psycopg.OperationalError as e:
        db_unavailable(f"DB 접속 불가: {e.__class__.__name__}")
    url = urlunsplit(base._replace(path="/" + TEST_DB))
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")
    yield url
    os.environ["DATABASE_URL"] = old
    with psycopg.connect(admin, autocommit=True, connect_timeout=5) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')


@pytest.fixture
def conn(db_url):
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("TRUNCATE organizations, documents RESTART IDENTITY CASCADE")
        c.execute("INSERT INTO organizations (id, name, org_type) VALUES (1, '시험동아리', 'club')")
        c.execute("""INSERT INTO documents (id, source, org_id, org_resolved_by, doc_type, title, report_month,
                     file_path, content_hash, pii_masked) VALUES
                     (1, 'club_union', 1, 'upload_context', 'activity_report', 'a.pdf', '2030-03-01',
                      'club_union/a.pdf', 'h1', true)""")
        rows = [("React 스터디 1회차", "study"), ("React 스터디 2회차", "study"), ("React 스터디 3회차", "study"),
                ("운영진 정기회의", "meeting"), ("운영진 정기회의", "meeting"), ("혼자 한 일", "project")]
        for i, (t, typ) in enumerate(rows, 1):
            c.execute("""INSERT INTO activities (id, document_id, org_id, activity_month, activity_date, activity_type, title,
                         body, source_page, item_index, evidence_quote, extraction_model, prompt_version, structured_at, extracted_at)
                         VALUES (%s, 1, 1, '2030-03-01', '2030-03-02', %s, %s, %s, %s, %s, %s, 'fake', 'v1', now(), now())""",
                      (i, typ, t, t, i, i - 1, t))
        yield c


def snapshot(c):
    return (c.execute("SELECT title, activity_type, status FROM club_projects ORDER BY title").fetchall(),
            c.execute("SELECT id, project_id IS NOT NULL FROM activities ORDER BY id").fetchall())


def test_group_projects_creates_and_links(conn):
    res = P.group_projects(conn)
    assert len(res["groups"]) == 1
    assert conn.execute("SELECT title, activity_type FROM club_projects").fetchall() == [("React 스터디", "study")]
    assert conn.execute("SELECT array_agg(id ORDER BY id) FROM activities WHERE project_id IS NOT NULL"
                        ).fetchone()[0] == [1, 2, 3]


def test_evidence_is_stored(conn):
    conn.execute("UPDATE activities SET activity_date = '2030-03-04', location = '미래관', participant_raw = '12명' WHERE id = 1")
    conn.execute("UPDATE activities SET activity_date = '2030-03-11', location = '미래관', participant_raw = '12명', title = 'React 이야기' WHERE id = 2")
    P.group_projects(conn)
    ev, ver = conn.execute("SELECT grouping_evidence, grouping_version FROM club_projects").fetchone()
    assert ver == P.GROUPING_VERSION
    assert any("weekly_same_place" in e["rules"] and sorted(e["pages"]) == [1, 2] for e in ev)


def test_dry_run_changes_nothing(conn):
    P.group_projects(conn, dry_run=True)
    assert conn.execute("SELECT count(*) FROM club_projects").fetchone()[0] == 0


def test_rerun_is_idempotent(conn):
    P.group_projects(conn)
    first = snapshot(conn)
    P.group_projects(conn)
    P.group_projects(conn)
    assert snapshot(conn) == first
    assert conn.execute("SELECT count(*) FROM club_projects").fetchone()[0] == 1


def test_rerun_removes_stale_auto_link(conn):
    P.group_projects(conn)
    conn.execute("UPDATE activities SET title = '완전히 다른 이름의 모임' WHERE id = 3")
    P.group_projects(conn)
    assert conn.execute("SELECT project_id IS NULL FROM activities WHERE id = 3").fetchone()[0]
    assert conn.execute("SELECT count(*) FROM activities WHERE project_id IS NOT NULL").fetchone()[0] == 2


def test_verified_project_and_its_links_are_untouched(conn):
    P.group_projects(conn)
    conn.execute("UPDATE club_projects SET review_status = 'verified', title = '사람이 고친 이름'")
    conn.execute("UPDATE activities SET title = '완전히 다른 이름의 모임' WHERE id = 3")   # 규칙대로면 풀릴 연결
    P.group_projects(conn)
    assert conn.execute("SELECT title, review_status FROM club_projects").fetchall() == [("사람이 고친 이름", "verified")]
    assert conn.execute("SELECT count(*) FROM activities WHERE project_id IS NOT NULL").fetchone()[0] == 3


def test_verified_activity_link_protects_its_project(conn):
    P.group_projects(conn)
    pid = conn.execute("SELECT project_id FROM activities WHERE id = 1").fetchone()[0]
    conn.execute("UPDATE activities SET review_status = 'verified' WHERE id = 1")
    P.group_projects(conn)
    assert conn.execute("SELECT project_id FROM activities WHERE id = 1").fetchone()[0] == pid   # 연결 유지
    assert conn.execute("SELECT count(*) FROM club_projects WHERE id = %s", (pid,)).fetchone()[0] == 1
