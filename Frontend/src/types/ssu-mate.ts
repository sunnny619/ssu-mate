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
  type: "기획안" | "운영안" | "결과보고서";
  year: number;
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

export type RichMatchItem = {
  clubId: string;
  fit: number;
  reasons: string[];
  docIndexes: number[];
};

export type SimilarProgram = {
  id: string;
  title: string;
  similarity: number;
  target?: string;
  purpose: string;
  method?: string;
  period?: string;
  size?: string;
  satisfaction?: string;
  improvements?: string[];
  components?: string[];
  sources?: string[];
};

export type BriefSection = {
  title: string;
  body: string;
};

export type IdeaBlock = {
  title: string;
  body: string;
  internal: string;
  external?: string;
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
  chips?: string[];
  kind?: "match" | "profile" | "plan" | "mail" | "richMatch" | "similarPrograms" | "brief" | "ideas" | "answer";
  answer?: ChatAnswer;
  pending?: boolean;
  isError?: boolean;
  clubIds?: string[];
  planId?: string;
  mailId?: string;
  externalSearch?: boolean;
  richMatchItems?: RichMatchItem[];
  similarPrograms?: SimilarProgram[];
  aiJudgment?: string;
  briefSections?: BriefSection[];
  briefProposal?: string;
  briefEvidenceCount?: number;
  ideaBlocks?: IdeaBlock[];
  ideaFooter?: string;
};

export type ChatSession = {
  id: string;
  title: string;
  date: string;
  messages: ChatMessage[];
};

export type Plan = {
  id: string;
  title: string;
  topic: string;
  target: string;
  period: string;
  budget: string;
  clubIds: string[];
  assetIds: string[];
  createdAt: string;
  status?: string;
  purpose?: string;
  necessity?: string;
  necessityEvidenceIndexes?: number[];
  targetList?: string[];
  expectedSize?: string;
  expectedSizeIsSuggestion?: boolean;
  steps?: string[];
  internalSources?: string[];
  evidenceCount?: number;
  externalUsed?: boolean;
};

export type MailDraft = {
  id: string;
  clubId: string;
  purpose: string;
  tone: string;
  subject: string;
  body: string;
  createdAt: string;
  usedInfo?: string[];
};

export type Brief = {
  club: string;
  from: number;
  to: number;
  what: string;
  when: string;
};
