"""structuring restore: llm_runs 에 남은 출력으로 auto 결과를 되돌린다 (API 호출 없음)."""
import json

from structuring import restore as rs
from structuring.runner import Runner
from test_structuring import GOOD_ACT, FakeClient, conn, db_url, page, q, run  # noqa: F401  (fixture 재사용)

V2_ACT = {"pages": [page(1, activity_type="study", topics=["ai"], roles=["데이터"], startup_signals=[]), page(2)]}


def act(conn):
    return conn.execute("SELECT activity_type, prompt_version, roles FROM activities WHERE id = 1").fetchone()


def v1_then_v2(conn):
    Runner(conn, FakeClient(GOOD_ACT), version="v1", run_label="L1").run(["activities"])
    Runner(conn, FakeClient(V2_ACT), version="v2", redo=True).run(["activities"])
    assert act(conn)[:2] == ("study", "v2")


def test_restore_puts_back_the_run_output_without_calling_the_api(conn):
    v1_then_v2(conn)
    res = rs.restore(conn, "v1", "L1", names=["activities"], printer=lambda x: None)
    assert res["activities"]["restored"] == 2 and not res["activities"]["missing"]
    assert act(conn) == ("project", "v1", ["개발", "기획"])
    assert q(conn, "SELECT count(*) FROM activity_topics t JOIN topics p ON p.id = t.topic_id "
                   "WHERE t.activity_id = 1 AND p.code = 'web_app'") == 1
    assert q(conn, "SELECT count(*) FROM activity_topics t JOIN topics p ON p.id = t.topic_id "
                   "WHERE t.activity_id = 1 AND p.code = 'ai'") == 0                        # v2 의 분야는 사라짐
    assert q(conn, "SELECT prompt_version FROM startup_signals WHERE activity_id = 1") == "v1"


def test_distribution_is_all_v1_after_restore(conn):
    v1_then_v2(conn)
    rs.restore(conn, "v1", "L1", names=["activities"], printer=lambda x: None)
    d = rs.version_distribution(conn)
    assert d["rows"]["활동 (activities)"] == {"v1": 2}
    assert {k.split("/")[1] for k in d["last_run"] if k.startswith("activities/")} == {"v1"}
    assert "v1 2건" in rs.render_distribution(d)


def test_restore_leaves_a_run_record_so_the_same_version_skips(conn):
    v1_then_v2(conn)
    rs.restore(conn, "v1", "L1", names=["activities"], printer=lambda x: None)
    assert q(conn, "SELECT count(*) FROM llm_runs WHERE run_label = 'restore:L1'") == 2
    assert q(conn, "SELECT count(*) FROM llm_runs WHERE run_label = 'restore:L1' AND input_tokens IS NOT NULL") == 0
    c = FakeClient(GOOD_ACT)
    s = Runner(conn, c, version="v1").run(["activities"])
    assert (s.skipped, s.calls) == (2, 0)                    # 같은 버전이면 건너뜀 (다시 호출하지 않음)


def test_restore_skips_reviewed_rows(conn):
    v1_then_v2(conn)
    conn.execute("UPDATE activities SET review_status = 'verified' WHERE id = 1")
    res = rs.restore(conn, "v1", "L1", names=["activities"], printer=lambda x: None)
    assert (res["activities"]["protected"], res["activities"]["restored"]) == (1, 1)   # 검수된 활동만 건너뜀
    assert act(conn)[:2] == ("study", "v2")                                           # 검수된 행은 그대로
    assert q(conn, "SELECT prompt_version FROM activities WHERE id = 2") == "v1"      # 나머지는 되돌림


def test_unknown_run_label_changes_nothing(conn):
    v1_then_v2(conn)
    res = rs.restore(conn, "v1", "없는-회차", names=["activities"], printer=lambda x: None)
    assert res["activities"]["restored"] == 0 and len(res["activities"]["missing"]) == 2
    assert act(conn)[:2] == ("study", "v2")


def test_dry_run_changes_nothing(conn):
    v1_then_v2(conn)
    res = rs.restore(conn, "v1", "L1", names=["activities"], dry_run=True, printer=lambda x: None)
    assert res["activities"]["restored"] == 2
    assert act(conn)[:2] == ("study", "v2")
    assert q(conn, "SELECT count(*) FROM llm_runs WHERE run_label LIKE 'restore:%'") == 0


def test_restore_picks_the_last_ok_output_of_that_run_label(conn):
    Runner(conn, FakeClient(GOOD_ACT), version="v1", run_label="L1").run(["activities"])
    out = json.loads(conn.execute("SELECT output::text FROM llm_runs WHERE target_id = 1").fetchone()[0])
    assert out["evidence_quote"].startswith("교내 중고 교재")                    # 대상 1건의 출력이 저장돼 있다
