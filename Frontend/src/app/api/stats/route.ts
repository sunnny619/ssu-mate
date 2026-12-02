import { forward, upstreamConfig, NOT_CONFIGURED } from "@/lib/upstream";

export const dynamic = "force-dynamic";

// 홈과 마이페이지가 쓰는 실제 데이터 요약 (읽기 전용). 토큰은 서버에서만 붙인다.
export async function GET() {
  if (!upstreamConfig()) return NOT_CONFIGURED();
  return forward("/api/stats", { method: "GET" });
}
