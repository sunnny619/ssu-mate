# -*- coding: utf-8 -*-
"""정답 수정 (2026-12-01): Backend/structuring/prompts/DEFINITIONS.md 의 정의와 어긋나는 정답만 고친다.

원본 활동 정의(data_clubs.A)의 유형, 역할은 PDF 를 만드는 데도 쓰인다 (스터디 회차 펼치기, 장소 칸 문구).
그래서 거기를 고치면 이미 있는 PDF 와 정답이 어긋난다. 정답 수정은 이 파일에 모아 정답을 쓸 때만 덮어쓴다.
각 수정은 before 를 함께 적고, build.py 가 실제 정답과 before 가 다르면 멈춘다 (엉뚱한 곳을 고치지 않게).
고친 내역 표(eval/LABEL_CHANGES.md)는 이 파일에서 만든다.

판단 원칙
  - 정의와 분명히 어긋나는 것만 고친다. 정의로 판단이 갈리는 것은 고치지 않고 HELD 에 이유를 적는다.
  - 역할: 본문, 장소 칸에 드러난 역할 + 정의의 '분명한 것' 목록(코딩, 개발 실습 → 개발 / UI, 그래픽 → 디자인 /
    데이터 분석, 모델 학습 → 데이터 / 모집, 행사 운영 → 운영)에 해당하는 것만. 페이지 단위로 본다.
"""
AR = "club_union/activity_reports/"
MM = "club_union/meeting_minutes/"
D_TYPE = "1. 활동 유형"
D_SIG = "2. 창업 신호"
D_PAIN = "3. 애로사항"
D_ROLE = "4. 역할"
NOT_SHOWN = "본문, 장소 칸에 드러나지 않고 '분명한 것' 목록에도 없음"

# (문서, 페이지) → [(칸, 이전, 이후, 근거 정의, 설명)]
ACTIVITY = {
    # ── 활동 유형 ──
    (AR + "pixel_2026-04.pdf", 2): [("activity_type", "study", "event", D_TYPE,
                                    "졸업생 2명을 초청한 한 번의 포트폴리오 크리틱 (일회성 크리틱은 event)")],
    (AR + "neuron_2026-11.pdf", 1): [("activity_type", "project", "competition", D_TYPE,
                                     "이 페이지에서 일어난 일은 창업경진대회 출전, 본선 진출 (프로젝트 연결은 project_id)")],
    # ── 창업 신호 ──
    (AR + "growup_2026-11.pdf", 1): [
        ("roles", ["기획", "마케팅"], [], D_ROLE, NOT_SHOWN)],
    # ── 역할: 드러나지 않은 역할 제거 ──
    (AR + "codeitda_2026-09.pdf", 2): [("roles", ["기획", "개발"], ["개발"], D_ROLE, "기획: " + NOT_SHOWN)],
    (AR + "codeitda_2026-10.pdf", 4): [("roles", ["기획", "운영"], ["운영"], D_ROLE, "기획: " + NOT_SHOWN)],
    **{(AR + "growup_2026-03.pdf", p): [("roles", ["기획"], [], D_ROLE, "린 스타트업 스터디. " + NOT_SHOWN)]
       for p in (1, 3, 5, 6)},
    (AR + "growup_2026-04.pdf", 1): [("roles", ["기획", "마케팅"], [], D_ROLE, "고객 인터뷰, 수익 모델 논의. " + NOT_SHOWN)],
    (AR + "growup_2026-04.pdf", 2): [("roles", ["기획"], [], D_ROLE, "린 스타트업 스터디 마무리. " + NOT_SHOWN)],
    (AR + "growup_2026-05.pdf", 1): [("roles", ["기획", "마케팅"], [], D_ROLE,
                                     "노코드 시제품 제작. 기획, 마케팅: " + NOT_SHOWN + " (노코드를 개발로 볼지는 보류)")],
    (AR + "growup_2026-06.pdf", 1): [("roles", ["기획"], ["운영"], D_ROLE,
                                     "기획: " + NOT_SHOWN + ". '개발자 모집 공고를 냈습니다' = 모집 → 운영")],
    (AR + "growup_2026-06.pdf", 2): [("roles", ["기획", "마케팅"], [], D_ROLE, "경진대회 참가, 수상. " + NOT_SHOWN)],
    (AR + "growup_2026-07.pdf", 1): [("roles", ["기획", "마케팅"], [], D_ROLE,
                                     "고객 인터뷰, 모집 결과 언급. " + NOT_SHOWN + " (모집 공고를 이 달에 낸 것은 아님)")],
    (AR + "growup_2026-08.pdf", 1): [("roles", ["기획", "개발"], ["개발"], D_ROLE,
                                     "'MVP 개발을 진행' 은 드러남, 기획: " + NOT_SHOWN)],
    (AR + "growup_2026-09.pdf", 1): [("roles", ["기획", "마케팅"], [], D_ROLE, "출시, 가입자 수. " + NOT_SHOWN)],
    (AR + "growup_2026-10.pdf", 1): [("roles", ["기획", "데이터"], ["데이터"], D_ROLE,
                                     "'거래 데이터로 가격 추천 모델 실험' = 데이터, 기획: " + NOT_SHOWN)],
    (AR + "growup_2026-10.pdf", 2): [("roles", ["기획"], [], D_ROLE, "외부 멘토링 참가. " + NOT_SHOWN)],
    (AR + "growup_2026-11.pdf", 3): [("roles", ["기획"], [], D_ROLE, "데모데이 발표. " + NOT_SHOWN)],
    (AR + "lockpick_2026-05.pdf", 2): [("roles", ["개발", "운영"], ["개발"], D_ROLE,
                                       "서버 구축 = 개발. 운영: 모집, 행사 운영이 아님 (서버 운영은 목록에 없음)")],
    (AR + "lockpick_2026-06.pdf", 1): [("roles", ["개발", "운영"], ["개발"], D_ROLE,
                                       "클라우드 이전 = 개발. 운영: 모집, 행사 운영이 아님")],
    (AR + "neuron_2026-06.pdf", 1): [("roles", ["개발", "데이터"], ["개발"], D_ROLE,
                                     "1차 버전 완성, 화면 = 개발. 데이터: 이 페이지에 데이터 분석, 모델 학습이 없음")],
    (AR + "neuron_2026-09.pdf", 1): [("roles", ["개발", "데이터"], ["개발"], D_ROLE,
                                     "서버 이전 = 개발. 데이터: 이 페이지에 데이터 분석, 모델 학습이 없음")],
    # ── 역할: 분명한데 빠진 역할 추가 ──
    (AR + "neuron_2026-03.pdf", 2): [("roles", [], ["개발", "데이터"], D_ROLE,
                                     "'PyTorch로 MNIST 분류 모델을 직접 구현' = 코딩 실습(개발) + 모델 학습(데이터)")],
    **{(AR + "neuron_2026-03.pdf", p): [("roles", [], ["데이터"], D_ROLE, "딥러닝 기초 스터디 회차 = 모델 학습")]
       for p in (3, 5, 6)},
    (AR + "neuron_2026-04.pdf", 1): [("roles", [], ["데이터"], D_ROLE, "CNN, RNN, 이미지 분류 = 모델 학습")],
    **{(AR + "neuron_2026-04.pdf", p): [("roles", [], ["데이터"], D_ROLE, "딥러닝 기초 스터디 회차 = 모델 학습")]
       for p in (2, 3, 4)},
    (AR + "neuron_2026-05.pdf", 1): [("roles", [], ["개발", "데이터"], D_ROLE,
                                     "'허깅페이스로 사전학습 모델을 불러와 문장 분류 실습' = 코딩 실습 + 모델 학습")],
    **{(AR + "neuron_2026-05.pdf", p): [("roles", [], ["데이터"], D_ROLE, "딥러닝 기초 스터디 회차 = 모델 학습")]
       for p in (3, 4, 5, 6)},
    (AR + "neuron_2026-06.pdf", 2): [("roles", [], ["데이터"], D_ROLE, "'각자 만든 모델을 발표' = 모델 학습")],
    (AR + "pixel_2026-09.pdf", 1): [("roles", ["디자인"], ["디자인", "운영"], D_ROLE, "'워크숍을 열었습니다' = 행사 운영")],
}

# 회의록 → [(종류, 섹션, 인용, 이전, 이후, 근거 정의, 설명)]  이전/이후 None = 없음 (추가, 삭제)
MEETING = {
    MM + "lockpick_2026-05-27.pdf": [("pain", "논의안건", "새 실습 서버 구축에 기술 조언을 받을 곳이 없음",
                                      "tech", "mentoring", D_PAIN, "필요한 것은 사람의 기술 조언 (기술 조언도 mentoring)")],
    MM + "growup_2026-09-16.pdf": [("pain", "단위보고", "개발 직군 지원자는 없음", None, "people", D_PAIN,
                                    "실제로 겪는 문제(개발 인력을 구하지 못함)인데 정답에 빠져 있었음")],
}

# 만족도 응답 ID → (이전, 이후, 근거 정의, 설명)
SURVEY = {
    "A03": ("other", "promotion", D_PAIN, "심사 기준을 '미리 알려 주면' = 알릴 내용이 제때 닿지 않음"),
    "B06": ("funding", "admin", D_PAIN, "지원금 '사용 가능 항목'에 서버비가 없음 = 규정 (돈의 양이 아님)"),
    "C02": ("other", "mentoring", D_PAIN, "1:1 상담 시간이 짧음 = 행사 운영 방식 불만은 그 행사(멘토링)의 성격으로"),
}

# 메모 ID → (이전, 이후, 근거 정의, 설명)
NOTES = {
    "M08": ("other", "admin", D_PAIN, "생성형 AI 사용에 대한 '학교 기준'을 묻는 문의 = 규정"),
}

# 고치지 않은 것 (정의로 판단이 갈림, 또는 정답이 정의와 맞음) → 리포트에 함께 남긴다
HELD = [
    ("lockpick 웹 해킹, 리버싱 스터디, CTF 페이지의 역할 '개발'",
     "해킹 실습, 분석을 '코딩, 개발 실습'으로 볼지 정의만으로 갈림"),
    ("growup_2026-05 p1 노코드 시제품의 '개발'", "노코드 도구 사용을 개발로 볼지 갈림 (추가하지 않음)"),
    ("neuron_2026-07 p2 '공지사항 게시판 자동 수집'의 '데이터'", "데이터 수집을 데이터 분석으로 볼지 갈림"),
    ("만족도 A11 '발표 시간이 5분이라 짧음' (other)", "경진대회 발표 시간은 목록의 어느 분류에도 맞지 않아 other 가 정의와 맞음"),
    ("만족도 B15 '학교 SNS로 홍보해 주면' (promotion)", "알리는 일에 대한 요청이라 promotion 으로 둠"),
    ("메모 M04 '창업동아리 등록 절차를 문의함' (없음)", "절차를 묻는 것이지 문제를 겪는다는 내용이 아님"),
    ("활동 pixel_2026-11 p1, lockpick_2026-06 p1, edge v2 p2 의 유형", "모델 답과 달랐지만 정의로 정답이 틀렸다고 할 수 없음"),
]


# ─────────────────────────── 적용 ───────────────────────────
class LabelFixError(Exception):
    pass


def _fmt(v):
    if v is None:
        return "(없음)"
    if isinstance(v, list):
        return "[" + ", ".join(v) + "]" if v else "[]"
    return str(v)


def apply(labels_acts, labels_meet, survey_labels, note_labels):
    """정답 목록을 제자리에서 고치고 [(대상, 칸, 이전, 이후, 근거 정의, 설명)] 을 돌려준다.
    before 가 실제 정답과 다르거나 대상을 못 찾으면 LabelFixError."""
    rows, done = [], set()

    for a in labels_acts:
        key = (a["doc"], a["page_no"])
        if key not in ACTIVITY or not a["doc"].startswith("club_union/"):
            continue
        for field, before, after, defn, why in ACTIVITY[key]:
            g = a["llm"]
            cur = [s["type"] for s in g["startup_signals"]] if field == "startup_signals" else g[field]
            if cur != before:
                raise LabelFixError(f"{key} {field}: 정답이 {cur!r} 인데 before 는 {before!r}")
            if field == "startup_signals":
                g[field] = [s for s in g[field] if s["type"] in after]
            else:
                g[field] = list(after) if isinstance(after, list) else after
            rows.append((f"{a['doc'].replace(AR, '')} p{a['page_no']}", field, _fmt(before), _fmt(after), defn, why))
        done.add(key)
    missing = set(ACTIVITY) - done
    if missing:
        raise LabelFixError(f"정답에서 찾지 못한 활동: {sorted(missing)}")

    by_doc = {m["doc"]: m for m in labels_meet}
    for doc, fixes in MEETING.items():
        m = by_doc.get(doc)
        if m is None:
            raise LabelFixError(f"정답에서 찾지 못한 회의록: {doc}")
        for kind, section, quote, before, after, defn, why in fixes:
            if quote not in m["sections"].get(section, ""):
                raise LabelFixError(f"{doc} {section} 에 인용이 없음: {quote}")
            key_list, cat = ("pain_points", "category") if kind == "pain" else ("startup_signals", "type")
            qkey = "quote" if kind == "pain" else "evidence"
            items = m[key_list]
            hit = [x for x in items if x["section"] == section and x[qkey] == quote]
            if before is None:
                if hit:
                    raise LabelFixError(f"{doc}: 이미 있는 항목을 추가하려 함: {quote}")
                items.append({"org": m["org"], "section": section, cat: after, qkey: quote})
            else:
                if len(hit) != 1 or hit[0][cat] != before:
                    raise LabelFixError(f"{doc}: {quote} 의 {cat} 가 {before!r} 가 아님: {hit}")
                if after is None:
                    items.remove(hit[0])
                else:
                    hit[0][cat] = after
            label = "애로사항" if kind == "pain" else "창업 신호"
            rows.append((f"{doc.replace(MM, '')} [{section}] {quote[:30]}", label, _fmt(before), _fmt(after), defn, why))

    for labels, fixes, idkey, name in ((survey_labels, SURVEY, "response_id", "만족도"),
                                       (note_labels, NOTES, "note_id", "메모")):
        by_id = {x[idkey]: x for x in labels}
        for rid, (before, after, defn, why) in fixes.items():
            x = by_id.get(rid)
            cats = [p["category"] for p in x["pain_points"]] if x else None
            if cats != [before]:
                raise LabelFixError(f"{name} {rid}: 정답이 {cats!r} 인데 before 는 {before!r}")
            x["pain_points"][0]["category"] = after
            rows.append((f"{name} {rid}", "애로사항", before, after, defn, why))
    return rows


# business_entity 정의 확정 (2026-12-01): 사업자 등록, 법인 설립을 실제로 진행 중이거나 마침(서류 준비, 대표자 결정 등)은 포함,
# 희망, 막연한 계획, 멘토가 필요하다는 언급은 제외. 처음 고친 2건("준비 중, 목표 = 아직 일어나지 않음")은 이 정의에 어긋나 되돌렸다.
REVERTED = [
    ("growup_2026-11.pdf p1", "창업 신호", "[] (처음 수정)", "[business_entity]",
     "'공동대표 2명을 정하고 필요 서류를 준비하고 있습니다' = 진행 중 (서류 준비, 대표자 결정)"),
    ("growup_2026-11-18.pdf [논의안건] 12월 중 사업자등록을 마치는 것을 목표로 공동대표 2명을 정함", "창업 신호",
     "(없음) (처음 수정)", "business_entity", "'공동대표 2명을 정함' = 대표자 결정이 이미 이루어짐. 목표 시점만 미래"),
]
# 정답에 신호가 없는 것으로 유지하는 사례 (같은 정의로 제외)
BUSINESS_ENTITY_EXCLUDED = [
    ("neuron_2026-10-24.pdf [논의안건] 사업자등록, 지식재산권 같은 사업화 실무를 물어볼 멘토가 필요함",
     "멘토가 필요하다는 언급 (애로사항 mentoring 으로만 둠)"),
]


def changes_markdown(rows) -> str:
    lines = ["# 정답 수정 내역 (2026-12-01)", "",
             "정의: `Backend/structuring/prompts/DEFINITIONS.md`. 수정 원본: `data/fake/generator/data_label_fixes.py`",
             "(이 파일은 `python data/fake/generator/build.py --labels-only` 가 만든다).", "",
             f"## 고친 항목 ({len(rows)}건)", "",
             "| 문서, 페이지 | 칸 | 이전 | 이후 | 근거 정의 | 설명 |", "|---|---|---|---|---|---|"]
    lines += [f"| {t} | {f} | {b} | {a} | {d} | {w} |" for t, f, b, a, d, w in rows]
    lines += ["", f"## 고치지 않은 것 ({len(HELD)}건)", "", "| 대상 | 이유 |", "|---|---|"]
    lines += [f"| {t} | {w} |" for t, w in HELD]
    lines += ["", f"## business_entity 정의 확정으로 되돌린 항목 ({len(REVERTED)}건)", "",
              "정의: 사업자 등록, 법인 설립을 실제로 진행 중이거나 마침(서류 준비, 대표자 결정 등)은 포함. "
              "희망, 막연한 계획, 멘토가 필요하다는 언급은 제외. 처음에는 '준비 중, 목표 = 아직 일어나지 않음' 으로 둘 다 뺐으나 "
              "정의를 이렇게 정해 이전 정답으로 돌렸다 (위 '고친 항목' 표에서 두 줄이 빠진 이유).", "",
              "| 대상 | 칸 | 처음 수정 | 확정 | 설명 |", "|---|---|---|---|---|"]
    lines += [f"| {t} | {f} | {b} | {a} | {w} |" for t, f, b, a, w in REVERTED]
    lines += ["", "정답에 신호가 없는 것으로 유지: " + "; ".join(f"{t} ({w})" for t, w in BUSINESS_ENTITY_EXCLUDED)]
    return "\n".join(lines) + "\n"
