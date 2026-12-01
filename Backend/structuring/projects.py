"""같은 프로젝트\u00b7스터디의 여러 페이지를 club_projects 하나로 묶는다 (LLM 없이 규칙만).

입력은 current_activities 의 행 (LLM 이 만든 title, activity_type 이 이미 채워져 있어야 함).
같은 동아리 안에서만, project/study 유형만 묶는다. 확신이 낮으면 연결하지 않고 검수 목록으로 돌려준다.

다시 실행하면 자동 연결(review_status = auto)은 지우고 다시 만든다.
사람이 검수한 것(프로젝트 또는 그 프로젝트에 걸린 활동의 review_status 가 auto 가 아닌 것)은 건드리지 않고,
그 활동들은 묶는 입력에서도 뺀다.
"""
import difflib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from psycopg.types.json import Jsonb

GROUPABLE_TYPES = ("project", "study")          # 일회성 유형(competition, event, meeting, other)은 묶지 않음

# 핵심 이름 유사도 (difflib ratio). 테스트(test_projects.py)가 이 값에서 지표를 확인한다.
MERGE_THRESHOLD = 0.75      # 이 이상이고 유형이 같으면 같은 묶음
REVIEW_THRESHOLD = 0.60     # [REVIEW, MERGE) 는 연결하지 않고 검수 목록으로
MIN_PAGES = 2               # 페이지가 이보다 적은 묶음은 프로젝트를 만들지 않음

# ── 핵심 이름: 제목 끝의 회차, 버전, 진행 단계 표현을 뗀다 ──
_TAIL = [
    re.compile(r"[\(\[（]\s*\d+\s*[\)\]）]$"),                          # (3)
    re.compile(r"제?\s*\d+\s*(?:회차|주차|차시|회|주|차)$"),             # 3회차, 제2차, 4주차
    re.compile(r"\d+\s*차?\s*(?:버전|version|ver\.?|v)$", re.I),        # 1차 버전, 2차 version
    re.compile(r"(?:v|ver\.?)\s*\d+(?:\.\d+)*$", re.I),                 # v2
    re.compile(r"최종\s*(?:회차|회)?\s*(?:발표회?)?$"),                  # 최종, 최종 회차 발표
    re.compile(r"(?:시작|종료|마무리|완료|완성|착수|진행|개설|신설)$"),   # 진행 단계 표현
    re.compile(r"(?:발표회|발표|프로젝트)$"),
    re.compile(r"[-_:\u00b7,./~\s]+$"),                                      # 남은 구두점, 공백
]
_NOISE = re.compile(r"[^0-9a-z가-힣]+")


def strip_tail(text: str) -> str:
    """제목 끝의 꼬리를 더 뗄 게 없을 때까지 뗀다 (공백은 유지, 표시용)."""
    s = (text or "").strip()
    while True:
        for rx in _TAIL:
            n = rx.sub("", s).rstrip()
            if n != s and n:
                s = n
                break
        else:
            return s


def norm_key(display: str) -> str:
    """같은 이름인지 볼 키: 소문자, 공백, 특수문자 제거."""
    return _NOISE.sub("", display.lower())


def core_name(title: str | None, body: str | None = None) -> tuple[str, str]:
    """(표시용 핵심 이름, 비교용 키). title 이 비면 body 첫 줄. 둘 다 없으면 ('', '')."""
    src = (title or "").strip()
    if not src:
        lines = [ln.strip() for ln in (body or "").splitlines() if ln.strip()]
        src = lines[0] if lines else ""
    display = strip_tail(src)
    return display, norm_key(display)


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


# ── 묶기 ──
GROUPING_VERSION = "rules-v2"
# 구조 단서 점수. 쌍의 점수 합이 LINK_SCORE 이상이면 같은 묶음 후보.
SCORE_CORE_SIMILAR = 4      # 핵심 이름 유사도 >= MERGE_THRESHOLD (유형 같음)
SCORE_CONTAINS = 4          # 한쪽 핵심 이름이 다른 쪽 이름의 앞이나 뒤에 통째로 들어 있음 (4글자 이상, 예: 수강도우미 / 수강도우미시범배포)
MIN_CONTAINS_LEN = 4
USE_CONTAINS = True
SCORE_QUOTED = 4            # 따옴표 안 이름이 겹침 ('모아', "책다리")
SCORE_LATIN = 2             # 영문 단어(React, Docker 등)가 겹침. 단독으로는 부족, 다른 단서와 함께
SCORE_CADENCE = 3           # 같은 달, 같은 유형, 같은 장소, 같은 인원, 날짜 간격이 7의 배수 (회차 연쇄)
LINK_SCORE = 3
KEY_MAX_MONTH_GAP = 3       # 고유 키로 달을 넘어 잇는 것은 이 개월 수 안에서만 (인접한 달 우선)
KEY_MAX_CLUSTERS = 3        # 한 동아리에서 이만큼보다 많은 묶음에 나오는 영문 단어는 고유하지 않음
_STOP_LATIN = {"ai", "mvp", "ui", "ux", "api", "llm", "the", "and", "for", "github", "discord", "ppt"}
_QUOTED = re.compile("[\u2018\u201c'\"]([^'\"\u2019\u201d\\n]{2,20})[\u2019\u201d'\"]")
_LATIN = re.compile(r"[A-Za-z][A-Za-z0-9.+#]{2,}")


def unique_keys(title: str, body: str) -> tuple[set, set]:
    """(따옴표 안 이름, 영문 단어) - 제목과 본문에서."""
    text = f"{title or ''}\n{body or ''}"
    quoted = {norm_key(m) for m in _QUOTED.findall(text)} - {""}
    latin = {w.lower().rstrip(".") for w in _LATIN.findall(text)} - _STOP_LATIN
    return quoted, latin


def _squash(s):
    return re.sub(r"\s+", " ", s or "").strip()


@dataclass
class Page:
    id: int
    org_id: int
    month: object              # date
    type: str
    title: str
    body: str = ""
    is_ongoing: bool | None = None
    date: object = None
    location: str = ""
    participants: str = ""


@dataclass
class Group:
    org_id: int
    pages: list[Page]
    title: str
    type: str
    evidence: list = field(default_factory=list)

    @property
    def ids(self):
        return [p.id for p in self.pages]


@dataclass
class ReviewItem:
    org_id: int
    reason: str
    names: tuple[str, str]
    ratio: float
    page_ids: list[int]
    months: list[str] = field(default_factory=list)


class _UF:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def _mode(values, tie_key=None):
    c = Counter(values)
    top = max(c.values())
    best = sorted((v for v, n in c.items() if n == top), key=tie_key or (lambda v: (-len(v), v)))
    return best[0]


def _month_gap(a, b):
    return abs((a.year - b.year) * 12 + a.month - b.month)


def pair_evidence(a: Page, b: Page, ka: str, kb: str, qa, qb, la, lb, merge) -> tuple[int, list[str]]:
    """페이지 두 개 사이의 구조 단서 (점수, 규칙 이름). 핵심 이름이 같은 쌍은 이미 한 묶음이라 부르지 않는다."""
    if a.type != b.type:
        return 0, []
    score, rules = 0, []
    if similarity(ka, kb) >= merge:
        score += SCORE_CORE_SIMILAR
        rules.append("core_similar")
    short, long_ = sorted((ka, kb), key=len)
    if USE_CONTAINS and len(short) >= MIN_CONTAINS_LEN and (long_.startswith(short) or long_.endswith(short))             and "core_similar" not in rules:
        score += SCORE_CONTAINS
        rules.append("core_contains")
    near = _month_gap(a.month, b.month) <= KEY_MAX_MONTH_GAP
    if near and qa & qb:
        score += SCORE_QUOTED
        rules.append("quoted_name")
    if near and la & lb:
        score += SCORE_LATIN
        rules.append("latin_key")
    if (a.month == b.month and a.location and _squash(a.location) == _squash(b.location)
            and a.participants and _squash(a.participants) == _squash(b.participants)
            and a.date and b.date and a.date != b.date and (a.date - b.date).days % 7 == 0):
        score += SCORE_CADENCE
        rules.append("weekly_same_place")
    return score, rules


def group_org(pages: list[Page], merge=MERGE_THRESHOLD, review=REVIEW_THRESHOLD, min_pages=MIN_PAGES):
    """한 동아리의 페이지들 -> (묶음 목록, 검수 필요 목록).

    1) 핵심 이름이 같은 페이지는 한 클러스터.
    2) 클러스터 사이의 단서 점수(페이지 쌍 중 최고)가 LINK_SCORE 이상이면 잇는 후보.
    3) 이름으로 이미 굳어진 클러스터(페이지 2개 이상) 둘을 단서만으로 잇지 않는다 (검수 목록).
       한 클러스터가 굳어진 서로 다른 클러스터 둘 이상에 걸려도 잇지 않는다 (검수 목록).
    """
    pages = sorted((p for p in pages if p.type in GROUPABLE_TYPES), key=lambda p: (p.month, p.id))
    by_key = defaultdict(list)
    disp, keys_of = {}, {}
    for p in pages:
        d, k = core_name(p.title, p.body)
        if not k:
            continue
        by_key[k].append(p)
        disp[p.id] = d
        keys_of[p.id] = unique_keys(p.title, p.body)
    keys = sorted(by_key)
    idx = {k: i for i, k in enumerate(keys)}
    ctype = {k: _mode([p.type for p in by_key[k]]) for k in keys}
    months = {k: {p.month for p in by_key[k]} for k in keys}
    est = {k: len(by_key[k]) >= min_pages for k in keys}
    org_id = pages[0].org_id if pages else None
    # 너무 많은 묶음에 나오는 영문 단어는 고유 키가 아니다
    spread = Counter()
    for k in keys:
        for w in set().union(*(keys_of[p.id][1] for p in by_key[k])):
            spread[w] += 1
    generic = {w for w, n in spread.items() if n > KEY_MAX_CLUSTERS}
    for pid, (q, lt) in list(keys_of.items()):
        keys_of[pid] = (q, lt - generic)

    reviews: list[ReviewItem] = []

    def item(reason, a, b, r):
        return ReviewItem(org_id, reason, (a, b), round(r, 3), sorted(p.id for k in (a, b) for p in by_key[k]),
                          sorted({m.strftime("%Y-%m") for k in (a, b) for m in months[k]}))

    edges = {}                                              # (a, b) -> (점수, 규칙, (페이지 id, 페이지 id))
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            r = similarity(a, b)
            best = (0, [], None)
            for pa in by_key[a]:
                for pb in by_key[b]:
                    sc, rules = pair_evidence(pa, pb, a, b, keys_of[pa.id][0], keys_of[pb.id][0],
                                              keys_of[pa.id][1], keys_of[pb.id][1], merge)
                    if sc > best[0]:
                        best = (sc, rules, (pa.id, pb.id))
            if best[0] >= LINK_SCORE:
                edges[(a, b)] = best
            elif ctype[a] == ctype[b] and review <= r < merge:
                reviews.append(item("유사도가 기준값 근처", a, b, r))

    # 굳어진 클러스터 둘을 잇는 단서: 이름이 비슷하고 겹치는 달이 없을 때만 허용
    ok = {}
    for (a, b), ev in edges.items():
        if est[a] and est[b]:
            if "core_similar" in ev[1] and not (months[a] & months[b]):
                ok[(a, b)] = ev
            else:
                reason = ("같은 달에 비슷한 이름의 묶음이 둘" if "core_similar" in ev[1]
                          else "이름이 다른 두 묶음을 잇는 단서만 있음")
                reviews.append(item(reason, a, b, similarity(a, b)))
        else:
            ok[(a, b)] = ev
    anchors = defaultdict(set)
    for (a, b) in ok:
        if est[b] and not est[a]:
            anchors[a].add(b)
        if est[a] and not est[b]:
            anchors[b].add(a)
    ambiguous = {k for k, v in anchors.items() if len(v) >= 2}
    final = {}
    for (a, b), ev in ok.items():
        if a in ambiguous or b in ambiguous:
            reviews.append(item("여러 묶음과 비슷해 어디에 넣을지 불확실", a, b, similarity(a, b)))
        else:
            final[(a, b)] = ev
    uf = _UF(len(keys))
    for (a, b) in final:
        uf.union(idx[a], idx[b])
    comp = defaultdict(list)
    for k in keys:
        comp[uf.find(idx[k])].append(k)
    groups = []
    for ks in comp.values():
        ps = sorted((p for k in ks for p in by_key[k]), key=lambda p: (p.month, p.id))
        if len(ps) < min_pages:
            continue
        evid = [{"pages": list(ev[2]), "score": ev[0], "rules": ev[1]}
                for (a, b), ev in sorted(final.items()) if a in ks]
        groups.append(Group(org_id, ps, _mode([disp[p.id] for p in ps]), _mode([p.type for p in ps]), evid))
    groups.sort(key=lambda g: (g.pages[0].month, g.pages[0].id))
    seen, uniq = set(), []
    for r in reviews:
        key = (r.org_id, r.names, r.reason)
        if key not in seen:
            seen.add(key)
            uniq.append(r)
    return groups, uniq


def group_all(pages: list[Page], **kw):
    by_org = defaultdict(list)
    for p in pages:
        by_org[p.org_id].append(p)
    groups, reviews = [], []
    for org in sorted(by_org):
        g, r = group_org(by_org[org], **kw)
        groups += g
        reviews += r
    return groups, reviews


# ── 정답 대조 ──
def gold_from_labels(labels_path) -> dict:
    """{(doc, page_no): 프로젝트 키 또는 None}, 프로젝트 수"""
    L = json.loads(Path(labels_path).read_text(encoding="utf-8"))
    gold = {(a["doc"], a["page_no"]): a.get("project") for a in L["activities"]}
    return gold, len(L["projects"])


def score_grouping(assign: dict, gold: dict, n_gold_projects: int) -> dict:
    """assign: {페이지 키: 묶음 번호 (묶이지 않으면 없음)}, gold: {페이지 키: 정답 프로젝트 또는 None}.

    (a) 같은 정답 묶음의 페이지 쌍 중 맞게 묶은 비율
    (b) 정답이 다른데(또는 정답이 묶음 없음인데) 묶은 쌍의 수
    (c) 만든 프로젝트 수와 정답 수
    """
    keys = sorted(k for k in gold if k in assign)           # DB 에 있는 정답 페이지만 (assign 은 모든 현재 페이지)
    should = hit = wrong = 0
    wrong_pairs = []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            same_gold = gold[a] is not None and gold[a] == gold[b]
            ga, gb = assign.get(a), assign.get(b)
            same_pred = ga is not None and ga == gb
            if same_gold:
                should += 1
                hit += same_pred
            elif same_pred:
                wrong += 1
                wrong_pairs.append((a, b))
    return {"pairs_should": should, "pairs_hit": hit, "recall": hit / should if should else 1.0,
            "wrong_pairs": wrong, "wrong_examples": wrong_pairs[:20],
            "projects_made": len({v for v in assign.values() if v is not None}),
            "projects_gold": n_gold_projects}


# ── DB ──
def load_pages(conn) -> tuple[list[Page], dict]:
    """묶을 대상: 현재 문서의 활동 중, 검수된 프로젝트\u00b7활동에 걸리지 않은 것.
    반환: (Page 목록, {활동 id: (file_path, source_page)} 전체 현재 활동)"""
    rows = conn.execute("""
        SELECT a.id, a.org_id, a.activity_month, a.activity_type, a.title, a.body, a.is_ongoing,
               d.file_path, a.source_page, a.review_status, a.project_id, p.review_status,
               a.activity_date, a.location, a.participant_raw
        FROM current_activities a JOIN documents d ON d.id = a.document_id
        LEFT JOIN club_projects p ON p.id = a.project_id
        ORDER BY a.org_id, a.activity_month, a.id""").fetchall()
    pages, keys = [], {}
    for r in rows:
        keys[r[0]] = (r[7], r[8])
        if r[10] is not None and (r[9] != "auto" or r[11] != "auto"):
            continue                                        # 검수된 연결(활동 또는 프로젝트): 입력에서 뺀다
        pages.append(Page(id=r[0], org_id=r[1], month=r[2], type=r[3], title=r[4], body=r[5] or "", is_ongoing=r[6],
                          date=r[12], location=r[13] or "", participants=r[14] or ""))
    return pages, keys


def clear_auto(conn) -> int:
    """자동으로 만든 프로젝트를 지운다 (연결은 FK 가 NULL 로). 검수된 것과 검수된 활동이 걸린 프로젝트는 남김."""
    cur = conn.execute("""
        DELETE FROM club_projects p
        WHERE p.review_status = 'auto'
          AND NOT EXISTS (SELECT 1 FROM activities a WHERE a.project_id = p.id AND a.review_status <> 'auto')""")
    return cur.rowcount


def _status(g: Group) -> str:
    last = g.pages[-1].is_ongoing
    return "unknown" if last is None else ("ongoing" if last else "completed")


def write_groups(conn, groups: list[Group]) -> int:
    for g in groups:
        pid = conn.execute(
            "INSERT INTO club_projects (org_id, title, activity_type, status, grouping_evidence, grouping_version) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (g.org_id, g.title, g.type, _status(g), Jsonb(g.evidence), GROUPING_VERSION)).fetchone()[0]
        conn.execute("UPDATE activities SET project_id = %s WHERE id = ANY(%s)", (pid, g.ids))
        conn.execute("""INSERT INTO club_project_topics (project_id, topic_id)
                        SELECT DISTINCT %s, topic_id FROM activity_topics WHERE activity_id = ANY(%s)""",
                     (pid, g.ids))
    return len(groups)


def group_projects(conn, dry_run=False, labels_path=None, **kw) -> dict:
    """묶고(필요하면 DB 에 쓰고) 결과 요약을 돌려준다. 한 트랜잭션."""
    with conn.transaction():
        removed = 0 if dry_run else clear_auto(conn)
        pages, keys = load_pages(conn)                       # 지운 뒤에 읽어야 이전 자동 연결이 입력을 막지 않음
        groups, reviews = group_all(pages, **kw)
        if not dry_run:
            write_groups(conn, groups)

    res = {"groups": groups, "reviews": reviews, "removed": removed, "pages": len(pages)}
    if labels_path and Path(labels_path).exists():
        gold, n = gold_from_labels(labels_path)
        member = {pid: i for i, g in enumerate(groups) for pid in g.ids}
        assign = {keys[pid]: member.get(pid) for pid in keys}
        res["score"] = score_grouping(assign, gold, n)
    return res


def render(res, dry_run=False) -> str:
    groups, reviews = res["groups"], res["reviews"]
    out = [f"{'[dry-run] ' if dry_run else ''}대상 활동 {res['pages']}건 -> 프로젝트 {len(groups)}개 "
           f"(묶인 활동 {sum(len(g.pages) for g in groups)}건, 기존 자동 프로젝트 {res['removed']}개 지움)", ""]
    for g in groups:
        ms = f"{g.pages[0].month:%Y-%m}~{g.pages[-1].month:%Y-%m}"
        out.append(f"  org {g.org_id} [{g.type}] {g.title} ({len(g.pages)}건, {ms})")
    out += ["", f"검수 필요 {len(reviews)}건 (연결하지 않음)"]
    for r in reviews:
        out.append(f"  org {r.org_id} {r.names[0]} <-> {r.names[1]} ratio {r.ratio} ({r.reason}; {', '.join(r.months)})")
    sc = res.get("score")
    if sc:
        out += ["", "정답 대비",
                f"  (a) 같은 묶음이어야 할 쌍 {sc['pairs_hit']}/{sc['pairs_should']} 맞게 묶음 ({sc['recall'] * 100:.1f}%)",
                f"  (b) 잘못 묶은 쌍 {sc['wrong_pairs']}개",
                f"  (c) 만든 프로젝트 {sc['projects_made']}개 / 정답 {sc['projects_gold']}개"]
        for a, b in sc["wrong_examples"][:10]:
            out.append(f"      잘못 묶음: {a} / {b}")
    return "\n".join(out)
