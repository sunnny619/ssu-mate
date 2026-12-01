import type { Asset, Brief, Club, Division } from "@/types/ssu-mate";
import generatedClubs from "./clubs.generated.json";

export const DIVISIONS: Division[] = [
  "교양분과",
  "연대사업분과",
  "연행예술분과",
  "종교분과",
  "창작전시분과",
  "체육분과",
  "학술분과",
];

export const MONTHS = ["9월", "10월", "11월", "12월", "1월", "2월", "3월", "4월", "5월", "6월", "7월", "8월"];

// 동아리 탐색 데이터: python -m tools.export_clubs 가 DB 에서 만든다 (목업이 아님). 다시 만들려면 Backend 에서 export_clubs 를 실행.
export const CLUBS = generatedClubs.clubs as unknown as Club[];
export const CLUBS_META = generatedClubs.meta as { fake: boolean; generatedAt: string; dataEnd: string | null };

export const INITIAL_ASSETS: Asset[] = [
  {
    id: "a1",
    type: "기획안",
    year: 2025,
    event: "2025 예비창업 부트캠프",
    file: "2025_예비창업부트캠프_기획안.hwpx",
    gist: "재학생 40명 대상 4주 부트캠프. 아이디어 검증, 린캔버스, IR 순서. 예산 1,800만원.",
  },
  {
    id: "a2",
    type: "운영안",
    year: 2025,
    event: "2025 예비창업 부트캠프",
    file: "2025_예비창업부트캠프_운영안.hwpx",
    gist: "주차별 운영 시나리오와 멘토 배정표. 멘토 1인당 2팀 배정, 회차당 3시간.",
  },
  {
    id: "a3",
    type: "결과보고서",
    year: 2025,
    event: "2025 예비창업 부트캠프",
    file: "2025_예비창업부트캠프_결과보고서.hwpx",
    gist: "수료 32명, 수료율 80%, 만족도 4.3/5. 개선점으로 실습 시간 부족과 멘토 매칭 편차 지적.",
  },
];

export const INITIAL_BRIEFS: Brief[] = [
  { club: "스타트온", from: 10, to: 11, what: "8월 활동보고서가 추가되었습니다 (IR 발표회 2회)", when: "2026.08.26" },
  { club: "코드너츠", from: 8, to: 9, what: "7월 활동보고서가 추가되었습니다 (해커톤 준비)", when: "2026.08.19" },
];
