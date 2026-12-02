// 브라우저에서 부르는 쪽: 같은 서버의 /api/chat, /api/sources 만 호출한다 (FastAPI 주소와 토큰은 모른다).
import type { ChatAnswer, SourceDetail, Stats } from "@/types/ssu-mate";

export type ApiFailKind = "not_configured" | "daily_quota" | "unauthorized" | "unreachable" | "other";
export type ApiResult<T> = { ok: true; data: T } | { ok: false; kind: ApiFailKind; message: string };

export const MSG_UNAUTHORIZED = "접근 권한이 없습니다.";
export const MSG_DISCONNECTED = "채팅 서버가 연결되지 않았습니다. 잠시 후 다시 시도해 주세요.";
export const MSG_OTHER = "답변을 가져오지 못했습니다. 잠시 후 다시 시도해 주세요.";

async function call<T>(url: string, init?: RequestInit): Promise<ApiResult<T>> {
  let res: Response;
  try {
    res = await fetch(url, init);
  } catch {
    return { ok: false, kind: "unreachable", message: MSG_DISCONNECTED };
  }
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    /* JSON 이 아니면 아래에서 일반 오류로 */
  }
  if (res.ok && body) return { ok: true, data: body as T };
  const err = (body ?? {}) as { error?: string; message?: string };
  if (res.status === 501 && err.error === "api_not_configured") return { ok: false, kind: "not_configured", message: MSG_DISCONNECTED };
  if (res.status === 401) return { ok: false, kind: "unauthorized", message: MSG_UNAUTHORIZED };
  if (err.error === "daily_quota" && typeof err.message === "string") return { ok: false, kind: "daily_quota", message: err.message };
  if (err.error === "unreachable") return { ok: false, kind: "unreachable", message: MSG_DISCONNECTED };
  // 서버가 준 message 는 사용자용 한국어 문장이다. 그 밖의 내용(스택트레이스, 원시 오류)은 화면에 내지 않는다.
  const safe = typeof err.message === "string" && err.message.length <= 200 ? err.message : MSG_OTHER;
  return { ok: false, kind: "other", message: safe };
}

export function askChat(question: string, history: { role: "user" | "assistant"; text: string }[]) {
  return call<ChatAnswer>("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, history }),
  });
}

export function fetchStats() {
  return call<Stats>("/api/stats");
}

const sourceCache = new Map<string, SourceDetail>();

export async function fetchSource(id: string): Promise<ApiResult<SourceDetail>> {
  const hit = sourceCache.get(id);
  if (hit) return { ok: true, data: hit };
  const res = await call<SourceDetail>(`/api/sources/${encodeURIComponent(id)}`);
  if (res.ok) sourceCache.set(id, res.data);
  return res;
}
