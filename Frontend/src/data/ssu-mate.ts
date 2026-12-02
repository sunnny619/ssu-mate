import type { Club, Division } from "@/types/ssu-mate";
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
