// 서버 전용: FastAPI 주소와 토큰은 서버 환경변수에서만 읽는다 (NEXT_PUBLIC_ 을 붙이지 않는다: 브라우저에 보이면 안 됨).
// 이 파일은 app/api 의 라우트 핸들러에서만 import 한다.

const TIMEOUT_MS = 90_000; // LLM 속도 제한 대기와 재시도를 감안

export function upstreamConfig(): { url: string; token: string | null } | null {
  const url = (process.env.SSU_MATE_API_URL ?? "").trim().replace(/\/+$/, "");
  if (!url) return null;
  return { url, token: (process.env.SSU_MATE_API_TOKEN ?? "").trim() || null };
}

export function jsonError(status: number, error: string, message: string) {
  return Response.json({ error, message }, { status });
}

export const NOT_CONFIGURED = () => jsonError(501, "api_not_configured", "API 가 설정되지 않았습니다.");

/** FastAPI 로 전달하고 응답(상태 코드와 JSON)을 그대로 돌려준다. 원시 오류는 서버 로그에만 남긴다. */
export async function forward(path: string, init: { method: "GET" | "POST"; body?: string }): Promise<Response> {
  const cfg = upstreamConfig();
  if (!cfg) return NOT_CONFIGURED();
  const headers: Record<string, string> = { Accept: "application/json" };
  if (init.body) headers["Content-Type"] = "application/json";
  if (cfg.token) headers["X-SSU-MATE-TOKEN"] = cfg.token;
  let res: Response;
  try {
    res = await fetch(`${cfg.url}${path}`, {
      method: init.method,
      headers,
      body: init.body,
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch (e) {
    const timeout = e instanceof Error && (e.name === "TimeoutError" || e.name === "AbortError");
    console.error("[ssu-mate] upstream request failed:", path, e instanceof Error ? e.message : "unknown");
    return timeout
      ? jsonError(504, "timeout", "응답이 너무 오래 걸립니다. 잠시 후 다시 시도해 주세요.")
      : jsonError(502, "unreachable", "서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.");
  }
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    console.error("[ssu-mate] upstream returned non-JSON:", path, res.status);
    return jsonError(502, "bad_upstream", "서버 응답을 읽을 수 없습니다. 잠시 후 다시 시도해 주세요.");
  }
  return Response.json(body, { status: res.status });
}
