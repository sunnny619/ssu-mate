"use client";

import { useEffect, useState } from "react";
import { fetchSource } from "@/lib/chat-api";
import type { ChatAnswer as Answer, SourceDetail } from "@/types/ssu-mate";

const TAG_CLASS: Record<string, string> = { 동아리: "club", 내부: "internal", 메모: "note", 제안: "proposal", 일반: "general" };

export const PENDING_TEXT = "자료를 찾는 중...";
export const ABSTAIN_TEXT = "자료에 없습니다";

export function ChatAnswerView({ answer, onSource }: { answer: Answer; onSource: (id: string) => void }) {
  return (
    <div className="ans">
      {answer.notice ? <div className="ans-notice" role="note">{answer.notice}</div> : null}
      <div className={answer.abstained ? "ans-body abstained" : "ans-body"}>
        {answer.abstained ? <div className="ans-abstain-title">{ABSTAIN_TEXT}</div> : null}
        {answer.sentences.filter((s) => !(answer.abstained && s.text.trim().replace(/\.$/, "") === ABSTAIN_TEXT)).map((s, i) => { // 제목과 같은 문장은 한 번만
          const more = s.total_sources - s.sources.length;
          return (
            <div className={s.tag === "제안" ? "ans-sent proposal" : "ans-sent"} key={i}>
              <span className={`tagchip ${TAG_CLASS[s.tag] ?? "general"}`}>{s.tag}</span>
              <span className="ans-text">{s.text}</span>
              {s.sources.length ? (
                <span className="srcrow">
                  {s.sources.slice(0, 3).map((src) => (
                    <button type="button" className="srcchip" key={src.id} title={src.file ?? src.label} onClick={() => onSource(src.id)}>
                      {src.label}
                    </button>
                  ))}
                  {more > 0 ? <span className="srcmore">외 {more}건</span> : null}
                </span>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function SourcePanel({ id, onClose }: { id: string; onClose: () => void }) {
  const [state, setState] = useState<{ id: string; detail?: SourceDetail; error?: string } | null>(null);

  useEffect(() => {
    let alive = true;
    fetchSource(id).then((r) => {
      if (!alive) return;
      setState(r.ok ? { id, detail: r.data } : { id, error: r.kind === "other" || r.kind === "unreachable" || r.kind === "unauthorized" || r.kind === "daily_quota" ? r.message : "출처를 불러오지 못했습니다." });
    });
    return () => {
      alive = false;
    };
  }, [id]);

  const loading = !state || state.id !== id;
  const d = !loading ? state?.detail : undefined;
  return (
    <div className="drawer-overlay" onClick={onClose}>
      <div className="drawer" onClick={(e) => e.stopPropagation()} role="dialog" aria-label="출처 상세">
        <div className="drawer-head">
          <h3>출처 상세</h3>
          <button className="iconbtn" onClick={onClose} aria-label="닫기">×</button>
        </div>
        <div className="drawer-body">
          {loading ? <div className="empty-small">불러오는 중...</div> : null}
          {!loading && state?.error ? <div className="empty-small">{state.error}</div> : null}
          {d ? (
            <div className="evidence-item">
              <h5>{d.label}</h5>
              <dl className="kv">
                {d.org ? (<><dt>동아리</dt><dd>{d.org}</dd></>) : null}
                <dt>문서</dt><dd>{d.file ?? "문서 파일 없음 (담당자 메모)"}</dd>
                <dt>페이지/회의일</dt><dd>{d.page_or_date || "-"}</dd>
              </dl>
              <div className="chart-title">원문 문장</div>
              <blockquote className="srcquote">{d.text}</blockquote>
              {d.refs.length > 1 ? (
                <>
                  <div className="chart-title">근거 문서 {d.refs.length}건</div>
                  <ul className="srcrefs">
                    {d.refs.map((r, i) => (<li key={i}>{[r.file, r.page_or_date].filter(Boolean).join(" ")}{r.where ? ` (${r.where})` : ""}</li>))}
                  </ul>
                </>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
