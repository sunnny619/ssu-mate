import type { NextRequest } from "next/server";
import { forward, jsonError, upstreamConfig, NOT_CONFIGURED } from "@/lib/upstream";

export const dynamic = "force-dynamic";

const MAX_QUESTION = 500;
const MAX_HISTORY = 4; // 최근 4턴만
const MAX_HISTORY_TEXT = 300;

type Turn = { role: "user" | "assistant"; text: string };

export async function POST(req: NextRequest) {
  if (!upstreamConfig()) return NOT_CONFIGURED();

  let input: unknown;
  try {
    input = await req.json();
  } catch {
    return jsonError(422, "invalid_request", "요청 형식이 올바르지 않습니다.");
  }
  const { question, history } = (input ?? {}) as { question?: unknown; history?: unknown };
  const q = typeof question === "string" ? question.trim() : "";
  if (!q || q.length > MAX_QUESTION) {
    return jsonError(422, "invalid_request", `질문은 1~${MAX_QUESTION}자로 입력해 주세요.`);
  }

  // history 는 텍스트만, 최근 4턴. 그 밖의 필드는 버린다.
  const turns: Turn[] = [];
  if (Array.isArray(history)) {
    for (const h of history.slice(-MAX_HISTORY)) {
      const r = (h as { role?: unknown })?.role;
      const t = (h as { text?: unknown })?.text;
      if ((r === "user" || r === "assistant") && typeof t === "string" && t.trim()) {
        turns.push({ role: r, text: t.trim().slice(0, MAX_HISTORY_TEXT) });
      }
    }
  }
  return forward("/api/chat", { method: "POST", body: JSON.stringify({ question: q, history: turns }) });
}
