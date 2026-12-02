import type { NextRequest } from "next/server";
import { forward, jsonError, upstreamConfig, NOT_CONFIGURED } from "@/lib/upstream";

export const dynamic = "force-dynamic";

const MAX_ID = 200;

function readId(raw: string): string {
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}

export async function GET(_req: NextRequest, ctx: RouteContext<"/api/sources/[id]">) {
  if (!upstreamConfig()) return NOT_CONFIGURED();
  const id = readId((await ctx.params).id);
  if (!id || id.length > MAX_ID) return jsonError(404, "not_found", "해당 출처를 찾을 수 없습니다.");
  return forward(`/api/sources/${encodeURIComponent(id)}`, { method: "GET" });
}
