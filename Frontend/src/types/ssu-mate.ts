export type Division =
  | "교양분과"
  | "연대사업분과"
  | "연행예술분과"
  | "종교분과"
  | "창작전시분과"
  | "체육분과"
  | "학술분과"
  | "미분류";

export type ClubDocument = {
  type: "활동보고서" | "회의록";
  date: string;
  title: string;
  aiFinding?: string;
  aiTags?: string[];
  file?: string;
};

export type ClubActivityFlow = {
  month: string;
  text: string;
};

export type Club = {
  id: string;
  name: string;
  division: Division;
  intro: string | null;
  head: { email: string } | null;
  members?: number;
  activityMonths?: string[];
  activity: number[];
  running: string[];
  talking: string[];
  tags: string[];
  docs: ClubDocument[];
  fields?: string[];
  activityFlow?: ClubActivityFlow[];
  aiSummary?: string;
  aiSummarySources?: string[];
  connection?: "높음" | "보통" | "낮음";
  connectionReasons?: string[];
  recommendedTypes?: string[];
};

export type Asset = {
  id: string;
  type: string;
  year: number | null;
  event: string;
  file: string;
  gist: string;
};

export type UserProfile = {
  name: string;
  email: string;
  rank: string;
  department: string;
  duty?: string;
};

// /api/chat 응답 (Backend 의 api/format.py 형식)
export type AnswerTag = "동아리" | "내부" | "메모" | "제안" | "일반";

export type ChatSource = {
  id: string;
  label: string;
  org: string;
  file: string | null;
  page_or_date: string;
};

export type ChatSentence = {
  text: string;
  tag: AnswerTag;
  sources: ChatSource[];
  total_sources: number;
};

export type ChatAnswer = {
  sentences: ChatSentence[];
  abstained: boolean;
  notice?: string;
};

// /api/sources/{id} 응답
export type SourceDetail = ChatSource & {
  text: string;
  refs: { file: string | null; page_or_date: string; where: string }[];
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  time: string;
  kind?: "answer";
  answer?: ChatAnswer;
  pending?: boolean;
  isError?: boolean;
};

export type ChatSession = {
  id: string;
  title: string;
  date: string;
  messages: ChatMessage[];
};

export type Brief = {
  club: string;
  month: string;
  what: string;
  from: number;
  to: number;
};

// /api/stats 응답 (Backend 의 api/stats.py)
export type Suggestion = { id: string; title: string; desc: string; question: string };

export type Stats = {
  club_count: number;
  document_count: number;
  internal_document_count: number;
  data_range: { first: string | null; last: string | null };
  months: string[];
  suggestions: Suggestion[];
  assets: Asset[];
  briefs: Brief[];
};
