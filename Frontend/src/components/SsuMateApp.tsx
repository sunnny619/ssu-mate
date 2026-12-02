"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  Bell,
  Bot,
  FileText,
  Grid2X2,
  LogOut,
  Menu,
  MessageCircle,
  Plus,
  Search,
  Send,
  Settings,
  UsersRound,
} from "lucide-react";
import { CLUBS, CLUBS_META, DIVISIONS } from "@/data/ssu-mate";
import { ChatAnswerView, PENDING_TEXT, SourcePanel } from "@/components/ChatAnswer";
import { askChat, fetchStats, MSG_DISCONNECTED, MSG_OTHER } from "@/lib/chat-api";
import type { Asset, Brief, ChatMessage, ChatSession, Club, Stats, UserProfile } from "@/types/ssu-mate";

type View = "chat" | "clubs" | "mypage";
type MyTab = "assets" | "briefs" | "recent";
type Screen = {
  view: View;
  myTab: MyTab;
  clubPageId: string | null;
};


const QUICK_ICONS: Record<string, typeof Search> = { plan: FileText, trend: Search, pain: Bell, startup: UsersRound };
const pad = (n: number) => String(n).padStart(2, "0");
const todayText = () => {
  const d = new Date();
  return `${d.getFullYear()}.${pad(d.getMonth() + 1)}.${pad(d.getDate())}`;
};
const monthText = (ym: string | null) => (ym ? ym.replace("-", ".") : "-");

const now = () => new Date().toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
const uid = (prefix: string) => `${prefix}${Date.now()}${Math.random().toString(16).slice(2, 7)}`;
const recentCount = (club: Club) => club.activity.slice(-3).reduce((sum, value) => sum + value, 0);
const totalCount = (club: Club) => club.activity.reduce((sum, value) => sum + value, 0);
const monthsOf = (club: Club) => club.activityMonths ?? [];
const lastActive = (club: Club) => monthsOf(club)[[...club.activity].map((value, index) => (value > 0 ? index : -1)).filter((index) => index >= 0).pop() ?? 0];

function createSession(): ChatSession {
  return { id: uid("s"), title: "새 대화", date: "오늘", messages: [] };
}

export function SsuMateApp() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [joinMode, setJoinMode] = useState(false);
  const [view, setView] = useState<View>("chat");
  const [myTab, setMyTab] = useState<MyTab>("assets");
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
    const [recent, setRecent] = useState<string[]>([]);
  const [toast, setToast] = useState("");
  const [query, setQuery] = useState("");
  const [division, setDivision] = useState("전체");
  const [sort, setSort] = useState("recent");
  const [clubPageId, setClubPageId] = useState<string | null>(null);
  const [sideOpen, setSideOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const busyRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const [stats, setStats] = useState<Stats | null>(null);
  const [statsFailed, setStatsFailed] = useState(false);
  const today = useMemo(() => todayText(), []);
  const assets: Asset[] = stats?.assets ?? [];            // 창업지원단 자료와 브리핑은 DB 에서 온다 (/api/stats)
  const briefs: Brief[] = stats?.briefs ?? [];
  const [sourceId, setSourceId] = useState<string | null>(null);

  const active = sessions.find((session) => session.id === activeId) ?? null;
  const clubsById = useMemo(() => new Map(CLUBS.map((club) => [club.id, club])), []);
  const currentScreen: Screen = { view, myTab, clubPageId };

  useEffect(() => {
    if (!user) return;
    let alive = true;
    fetchStats().then((r) => {                       // 홈과 마이페이지의 숫자, 자료, 브리핑, 추천 질문은 서버(DB)에서 온다
      if (!alive) return;
      if (r.ok) setStats(r.data);
      else setStatsFailed(true);
    });
    return () => {
      alive = false;
    };
  }, [user]);

  useEffect(() => {
    if (!user) return;

    const initialScreen: Screen = { view: "chat", myTab: "assets", clubPageId: null };
    if (!window.history.state?.ssuMateScreen) {
      window.history.replaceState({ ssuMateScreen: initialScreen }, "", window.location.href);
    }

    const handlePopState = (event: PopStateEvent) => {
      const screen = event.state?.ssuMateScreen as Screen | undefined;
      if (!screen) return;
      applyScreen(screen);
      setSideOpen(false);
      setSettingsOpen(false);
    };

    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, [user]);

  function applyScreen(screen: Screen) {
    setView(screen.view);
    setMyTab(screen.myTab);
    setClubPageId(screen.clubPageId);
  }

  function isSameScreen(a: Screen, b: Screen) {
    return a.view === b.view && a.myTab === b.myTab && a.clubPageId === b.clubPageId;
  }

  function navigate(next: Partial<Screen>, replace = false) {
    const nextScreen = { ...currentScreen, ...next };
    if (isSameScreen(currentScreen, nextScreen)) return;
    if (replace) {
      window.history.replaceState({ ssuMateScreen: nextScreen }, "", window.location.href);
    } else {
      window.history.pushState({ ssuMateScreen: nextScreen }, "", window.location.href);
    }
    applyScreen(nextScreen);
  }

  function flash(message: string) {
    setToast(message);
    window.setTimeout(() => setToast(""), 2200);
  }

  function login(form: FormData) {
    // 입력한 값만 쓴다. 로그인에는 이메일만 있으므로 이름은 이메일 앞부분, 직급과 부서는 비운다.
    const email = String(form.get("email") ?? "").trim();
    const profile: UserProfile = {
      name: (joinMode ? String(form.get("name") ?? "").trim() : "") || email.split("@")[0],
      email,
      rank: joinMode ? String(form.get("rank") ?? "") : "",
      department: joinMode ? String(form.get("department") ?? "") : "",
    };
    const session = createSession();
    setUser(profile);
    setSessions([session]);
    setActiveId(session.id);
  }

  function logout() {
    setUser(null);
    setSessions([]);
    setActiveId(null);
    setRecent([]);
    setView("chat");
    setSettingsOpen(false);
    flash("로그아웃했습니다");
  }

  function addMessage(message: Omit<ChatMessage, "id" | "time">): string {
    const messageId = uid("m");
    setSessions((current) =>
      current.map((session) =>
        session.id !== activeId
          ? session
          : {
              ...session,
              title: session.title === "새 대화" && message.role === "user" ? message.text.slice(0, 22) : session.title,
              messages: [...session.messages, { ...message, id: messageId, time: now() }],
            },
      ),
    );
    return messageId;
  }

  function patchMessage(sessionId: string, messageId: string, patch: Partial<ChatMessage>) {
    setSessions((current) =>
      current.map((session) =>
        session.id !== sessionId ? session : { ...session, messages: session.messages.map((m) => (m.id === messageId ? { ...m, ...patch } : m)) },
      ),
    );
  }

  function newChat() {
    const session = createSession();
    setSessions((current) => [session, ...current]);
    setActiveId(session.id);
    applyScreen({ view: "chat", myTab, clubPageId: null });
    window.history.replaceState({ ssuMateScreen: { view: "chat", myTab, clubPageId: null } }, "", window.location.href);
  }

  // 모든 질문(직접 입력, 칩, 퀵카드)은 /api/chat 으로 간다. 답은 근거가 붙은 실제 데이터 기반이다.
  // 기획안, 협업 메일 만들기는 숨겼다: 나중에 백엔드 /api/plan 이 생기면 이 자리와 ChatView 의 퀵카드 영역, ClubDetail 의 연락처 박스에 진입점을 다시 둔다.
  function sendText(text: string) {
    const value = text.trim();
    if (!value || !activeId) return;
    if (busyRef.current) {
      flash("답변을 기다리는 중입니다");
      return;
    }
    const history = recentHistory();
    addMessage({ role: "user", text: value });
    void askApi(value, history);
  }

  // 최근 4턴 (텍스트만). 답변 객체는 문장 텍스트를 이은 값이 text 에 들어 있다.
  function recentHistory(): { role: "user" | "assistant"; text: string }[] {
    const messages = sessions.find((session) => session.id === activeId)?.messages ?? [];
    return messages
      .filter((m) => !m.pending && !m.isError && m.text.trim())
      .slice(-4)
      .map((m) => ({ role: m.role, text: m.text }));
  }

  async function askApi(question: string, history: { role: "user" | "assistant"; text: string }[]) {
    const sessionId = activeId;
    if (!sessionId) return;
    busyRef.current = true;
    setBusy(true);
    const pendingId = addMessage({ role: "assistant", text: PENDING_TEXT, pending: true });
    const result = await askChat(question, history);
    busyRef.current = false;
    setBusy(false);
    if (result.ok) {
      const a = result.data;
      const text = a.abstained && !a.sentences.length ? "자료에 없습니다" : a.sentences.map((x) => x.text).join(" ");
      patchMessage(sessionId, pendingId, { kind: "answer", answer: a, text, pending: false, time: now() });
      return;
    }
    // API 미설정(501)과 연결 실패는 같은 안내: 시나리오 대체 응답은 없다
    patchMessage(sessionId, pendingId, { text: result.message || MSG_OTHER, pending: false, isError: true });
  }

  function openClub(clubId: string) {
    setRecent((current) => [clubId, ...current.filter((id) => id !== clubId)].slice(0, 8));
  }

  if (!user) {
    return <AuthScreen joinMode={joinMode} setJoinMode={setJoinMode} onSubmit={login} />;
  }

  return (
    <>
      <div className="app">
        <Rail user={user} view={view} myTab={myTab} settingsOpen={settingsOpen} setSettingsOpen={setSettingsOpen} onNavigate={(target) => {
          if (target === "chat") navigate({ view: "chat", clubPageId: null });
          else if (target === "clubs") navigate({ view: "clubs", clubPageId: null });
          else navigate({ view: "mypage", myTab: target, clubPageId: null });
        }} onLogout={logout} />
        <Sidebar
          open={sideOpen}
          sessions={sessions}
          activeId={activeId}
          user={user}
          view={view}
          onView={(nextView) => {
            navigate({ view: nextView, clubPageId: nextView === "clubs" ? null : clubPageId });
            setSideOpen(false);
          }}
          onNew={newChat}
          onSelect={(id) => {
            setActiveId(id);
            navigate({ view: "chat", clubPageId: null });
            setSideOpen(false);
          }}
        />
        <main className="main">
          {view === "chat" && active ? (
            <ChatView
              active={active}
              user={user}
              stats={stats}
              statsFailed={statsFailed}
              today={today}
              onSend={sendText}
              onSource={setSourceId}
              busy={busy}
              onMenu={() => setSideOpen((current) => !current)}
            />
          ) : null}
          {view === "clubs" ? (
            <ClubsView
              query={query}
              division={division}
              sort={sort}
              clubPageId={clubPageId}
              onQuery={setQuery}
              onDivision={setDivision}
              onSort={setSort}
              onBack={() => navigate({ view: "clubs", clubPageId: null }, true)}
              onMenu={() => setSideOpen((current) => !current)}
              onChat={() => navigate({ view: "chat", clubPageId: null })}
              onOpen={(id) => {
                openClub(id);
                navigate({ view: "clubs", clubPageId: id });
              }}
              onAsk={(id) => {
                navigate({ view: "chat", clubPageId: null });
                sendText(`${clubsById.get(id)?.name} 동아리 정보 알려줘`);
              }}
            />
          ) : null}
          {view === "mypage" ? (
            <MyPageView
              tab={myTab}
              setTab={setMyTab}
              assets={assets}
              briefs={briefs}
              loading={!stats && !statsFailed}
              failed={statsFailed}
              recent={recent}
              clubsById={clubsById}
              user={user}
              onMenu={() => setSideOpen((current) => !current)}
              onChat={() => navigate({ view: "chat", clubPageId: null })}
              onOpenClub={(id) => {
                openClub(id);
                navigate({ view: "clubs", clubPageId: id });
              }}
            />
          ) : null}
        </main>
      </div>
      <div className={toast ? "toast show" : "toast"}>{toast}</div>
      {sourceId ? <SourcePanel id={sourceId} onClose={() => setSourceId(null)} /> : null}
    </>
  );
}

function AuthScreen({ joinMode, setJoinMode, onSubmit }: { joinMode: boolean; setJoinMode: (value: boolean) => void; onSubmit: (form: FormData) => void }) {
  return (
    <div className="auth">
      <form className="auth-card" action={onSubmit}>
        <div className="auth-logo">
          <div className="logo-mark">S</div>
          <b>슈메이트</b>
          <span>SSU-MATE</span>
        </div>
        <h1>{joinMode ? "회원가입" : "로그인"}</h1>
        <p className="sub">{joinMode ? "이름, 이메일, 직급, 부서를 입력하세요." : "창업지원단 계정으로 들어가세요."}</p>
        <div className="tabs" role="tablist">
          <button type="button" role="tab" aria-selected={!joinMode} onClick={() => setJoinMode(false)}>로그인</button>
          <button type="button" role="tab" aria-selected={joinMode} onClick={() => setJoinMode(true)}>회원가입</button>
        </div>
        {joinMode ? (
          <>
            <label className="field">이름<input name="name" placeholder="이름" required /></label>
            <div className="row2">
              <label className="field">직급<select name="rank"><option>팀원</option><option>과장</option><option>팀장</option><option>센터장</option><option>교수</option></select></label>
              <label className="field">부서<select name="department"><option>창업지원단</option><option>교수학습혁신센터</option><option>진로취업센터</option></select></label>
            </div>
          </>
        ) : null}
        <label className="field">이메일<input name="email" type="email" placeholder="name@ssu.ac.kr" required /></label>
        <button className="btn block" type="submit">{joinMode ? "가입하고 시작하기" : "로그인"}</button>
        <div className="auth-note">기능명세서를 화면으로 확인하는 프로토타입입니다. 실제 인증은 동작하지 않으며, 어떤 값을 넣어도 들어갈 수 있습니다.</div>
      </form>
    </div>
  );
}

function Rail({ user, view, myTab, settingsOpen, setSettingsOpen, onNavigate, onLogout }: { user: UserProfile; view: View; myTab: MyTab; settingsOpen: boolean; setSettingsOpen: (value: boolean) => void; onNavigate: (target: "chat" | "clubs" | MyTab) => void; onLogout: () => void }) {
  const items = [
    { key: "chat" as const, label: "AI 채팅", icon: MessageCircle },
    { key: "clubs" as const, label: "동아리", icon: Grid2X2 },
    { key: "assets" as const, label: "자료", icon: FileText },
    { key: "briefs" as const, label: "브리핑", icon: Bell },
  ];
  return (
    <nav className="rail" aria-label="주요 메뉴">
      {items.map((item) => {
        const Icon = item.icon;
        const selected = view === item.key || (view === "mypage" && myTab === item.key);
        return (
          <button key={item.key} className="rail-item" aria-current={selected} onClick={() => onNavigate(item.key)}>
            <span className="ico"><Icon size={19} /></span><span className="lb">{item.label}</span>
          </button>
        );
      })}
      <div className="rail-spacer" />
      <div className="settings-wrap">
        <button className="rail-item" aria-expanded={settingsOpen} onClick={() => setSettingsOpen(!settingsOpen)}>
          <span className="ico"><Settings size={19} /></span><span className="lb">설정</span>
        </button>
        {settingsOpen ? (
          <div className="popmenu">
            <div className="em"><b>{[user.name, user.rank].filter(Boolean).join(" ")}</b>{user.email}</div>
            <button onClick={onLogout}><LogOut size={17} />로그아웃</button>
          </div>
        ) : null}
      </div>
      <div className="avatar">{user.name[0]}</div>
    </nav>
  );
}

function Sidebar({ open, sessions, activeId, user, view, onView, onNew, onSelect }: { open: boolean; sessions: ChatSession[]; activeId: string | null; user: UserProfile; view: View; onView: (view: View) => void; onNew: () => void; onSelect: (id: string) => void }) {
  const [search, setSearch] = useState("");
  const list = sessions.filter((session) => !search || session.title.includes(search));
  const groups: { label: string; items: ChatSession[] }[] = [];
  list.forEach((session) => {
    const lastGroup = groups.at(-1);
    if (lastGroup && lastGroup.label === session.date) lastGroup.items.push(session);
    else groups.push({ label: session.date, items: [session] });
  });
  return (
    <aside className={open ? "side open" : "side"}>
      <div className="side-top"><label className="search"><Search size={14} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="대화 검색" /></label></div>
      <div className="side-sec">
        <h4>메뉴</h4>
        <button className="navi" aria-current={view === "chat"} onClick={() => onView("chat")}><MessageCircle size={15} />채팅<span>{sessions.length}</span></button>
        <button className="navi" aria-current={view === "clubs"} onClick={() => onView("clubs")}><Grid2X2 size={15} />동아리 탐색<span>{CLUBS.length}</span></button>
        <button className="navi" aria-current={view === "mypage"} onClick={() => onView("mypage")}><FileText size={15} />마이페이지</button>
      </div>
      <div className="side-sec side-heading"><h4>대화</h4><button className="btn ghost sm" onClick={onNew}><Plus size={13} />새 대화</button></div>
      <div className="sessions">
        {list.length ? groups.map((group) => (
          <div key={group.label}>
            <div className="sess-date">{group.label}</div>
            {group.items.map((session) => {
              const last = session.messages.at(-1)?.text ?? "아직 대화가 없습니다";
              return <button key={session.id} className="sess" aria-current={session.id === activeId} onClick={() => onSelect(session.id)}><span className="t">{session.title}</span><span className="d">{last}</span></button>;
            })}
          </div>
        )) : <div className="empty-small">검색 결과가 없습니다.</div>}
      </div>
      <div className="side-bot"><div className="avatar">{user.name[0]}</div><div><div className="n">{user.name}</div><div className="m">{[user.department, user.rank].filter(Boolean).join(" · ") || user.email}</div></div></div>
    </aside>
  );
}

function ChatView({ active, user, stats, statsFailed, today, onSend, onSource, busy, onMenu }: { active: ChatSession; user: UserProfile; stats: Stats | null; statsFailed: boolean; today: string; onSend: (text: string) => void; onSource: (id: string) => void; busy: boolean; onMenu: () => void }) {
  const empty = active.messages.length === 0;
  const chatWrapRef = useRef<HTMLDivElement>(null);
  const lastMessageId = active.messages.at(-1)?.id;

  useEffect(() => {
    const chatWrap = chatWrapRef.current;
    if (!chatWrap) return;

    requestAnimationFrame(() => {
      chatWrap.scrollTo({
        top: chatWrap.scrollHeight,
        behavior: "smooth",
      });
    });
  }, [active.id, lastMessageId]);

  return (
    <>
      <Topbar onMenu={onMenu} title="슈메이트 에이전트" subtitle={stats ? `동아리 ${stats.club_count}곳 / 문서 ${stats.document_count}건 / 데이터 기준 ${monthText(stats.data_range.last)}` : statsFailed ? MSG_DISCONNECTED : "채팅 서버에 연결하는 중..."} icon={<Bot size={17} />} />
      {empty ? <HomeComposer user={user} onSend={onSend} stats={stats} statsFailed={statsFailed} today={today} /> : (
        <>
          <div className="chatwrap" ref={chatWrapRef}><div className="msgs">
            {active.messages.map((message) => (
              <MessageBubble key={message.id} message={message} onSource={onSource} />
            ))}
          </div></div>
          <Composer busy={busy} onSend={onSend} />
        </>
      )}
    </>
  );
}

function Topbar({ title, subtitle, icon, onMenu, actions }: { title: string; subtitle: string; icon?: React.ReactNode; onMenu: () => void; actions?: React.ReactNode }) {
  return (
    <div className="topbar">
      <button className="iconbtn mobonly" onClick={onMenu} aria-label="대화 목록 열기"><Menu size={18} /></button>
      {icon ? <div className="avatar pale">{icon}</div> : null}
      <div className="who"><div><div className="n">{title}</div><div className="s"><span className="dot" />{subtitle}</div></div></div>
      {actions ? <div className="actions">{actions}</div> : null}
    </div>
  );
}

function HomeComposer({ user, onSend, stats, statsFailed, today }: { user: UserProfile; onSend: (text: string) => void; stats: Stats | null; statsFailed: boolean; today: string }) {
  return (
    <div className="home"><div className="home-in">
      <h1 className="hero">안녕하세요, {user.name}님.</h1>
      <p className="hero-sub">학생 활동 데이터와 창업지원단의 기존 사업자료를 바탕으로 필요한 정보를 찾아드릴게요.<br />무엇을 확인하고 싶으신가요?</p>
      <p className="hero-date">오늘 {today}{stats ? ` / 데이터 기준 ${monthText(stats.data_range.last)}` : ""}</p>
      <ComposerFrame onSend={onSend} placeholder="궁금한 점을 물어보세요. 예: 이번 학기 기획 거리 보여줘" footer={stats ? `동아리 ${stats.club_count}곳, 창업지원단 자료 ${stats.internal_document_count}건` : "근거 기반 응답"} />
      {statsFailed ? <p className="hero-date">{MSG_DISCONNECTED}</p> : null}
      <div className="quick">{(stats?.suggestions ?? []).map((item) => {
        const Icon = QUICK_ICONS[item.id] ?? Search;
        return <button className="qc" key={item.id} onClick={() => onSend(item.question)}><Icon size={19} /><b>{item.title}</b><span>{item.desc}</span></button>;
      })}</div>
      {/* 기획안 만들기 진입점: 백엔드 /api/plan 이 생기면 여기에 버튼을 다시 둔다 (지금은 숨김) */}
      <div className="homefoot"><b>모든 답변에 근거가 붙습니다</b><span>활동보고서와 회의록의 시점과 건수를 함께 보여줍니다</span></div>
    </div></div>
  );
}

function Composer({ busy, onSend }: { busy?: boolean; onSend: (text: string) => void }) {
  return <div className="composer"><ComposerFrame busy={busy} onSend={onSend} placeholder="다음에 궁금한 점을 물어보세요" footer="근거 기반 응답" compact /><div className="hint">답변의 수치는 활동보고서와 회의록에서 가져온 값입니다.</div></div>;
}

function ComposerFrame({ busy = false, onSend, placeholder, footer, compact = false }: { busy?: boolean; onSend: (text: string) => void; placeholder: string; footer: string; compact?: boolean }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const isComposingRef = useRef(false);
  const lastSubmitRef = useRef({ text: "", at: 0 });
  const resizeTextarea = (textarea: HTMLTextAreaElement) => {
    const lineHeight = Number.parseFloat(window.getComputedStyle(textarea).lineHeight);
    const maxHeight = Number.isFinite(lineHeight) ? lineHeight * 10 : 240;
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, maxHeight)}px`;
    textarea.style.overflowY = textarea.scrollHeight > maxHeight ? "auto" : "hidden";
  };
  const clearTextarea = () => {
    if (!ref.current) return;
    ref.current.value = "";
    ref.current.style.height = compact ? "24px" : "52px";
    ref.current.style.overflowY = "hidden";
  };
  const submit = () => {
    const text = ref.current?.value.trim() ?? "";
    if (!text || busy) return; // 답변을 기다리는 중에는 보내지 않고, 입력한 글은 남겨 둔다

    const nowTime = Date.now();
    if (lastSubmitRef.current.text === text && nowTime - lastSubmitRef.current.at < 500) return;
    lastSubmitRef.current = { text, at: nowTime };

    onSend(text);
    clearTextarea();
  };

  return (
    <div className={compact ? "box composer-box" : "glow"}><div className={compact ? "" : "homebox"}>
      <textarea ref={ref} rows={compact ? 1 : 2} placeholder={placeholder} onCompositionStart={() => {
        isComposingRef.current = true;
      }} onCompositionEnd={() => {
        isComposingRef.current = false;
      }} onInput={(event) => resizeTextarea(event.currentTarget)} onKeyDown={(event) => {
        if (event.key === "Enter" && !event.shiftKey && !event.repeat && !event.nativeEvent.isComposing && !isComposingRef.current) {
          event.preventDefault();
          submit();
        }
      }} />
      <div className="composer-actions">
        <button type="button" className="modechip">{footer}</button>
        <button type="button" className="sendbtn" aria-label="보내기" disabled={busy} style={busy ? { opacity: 0.45, cursor: "not-allowed" } : undefined} onClick={() => {
          submit();
        }}><Send size={16} /></button>
      </div>
    </div></div>
  );
}

function MessageBubble({ message, onSource }: { message: ChatMessage; onSource: (id: string) => void }) {
  const isUser = message.role === "user";
  return (
    <div className={`msg ${isUser ? "me" : "ai"}`}>
      {!isUser ? <div className="avatar pale">S</div> : null}
      <div className={`bub${message.isError ? " err" : ""}${message.pending ? " pendingbub" : ""}`} aria-live={message.pending ? "polite" : undefined}>
        {message.kind === "answer" && message.answer ? <ChatAnswerView answer={message.answer} onSource={onSource} /> : <p>{message.text}</p>}
        <span className="time">{message.time}</span>
      </div>
    </div>
  );
}

function MiniChart({ club, big = false }: { club: Club; big?: boolean }) {
  const max = Math.max(...club.activity, 1);
  return (
    <>
      <div className={big ? "mini big" : "mini"}>{club.activity.map((value, index) => <i key={`${club.id}-${monthsOf(club)[index]}`} className={value >= max ? "hot" : ""} style={{ height: `${Math.max(3, Math.round((value / max) * (big ? 76 : 44)))}px` }} />)}</div>
      <div className="mini-x">{monthsOf(club).map((month) => <span key={month}>{month.replace("월", "")}</span>)}</div>
    </>
  );
}

function Tag({ kind }: { kind: "fact" | "ai" | "suggest" | "external" }) {
  const label = kind === "fact" ? "교내 근거 · 원문 확인 가능" : kind === "ai" ? "AI 분석" : kind === "suggest" ? "AI 제안 — 검토 필요" : "외부 리서치 · 추가 확인 필요";
  return <span className={`itag itag-${kind}`}>{label}</span>;
}

function ClubsView({ query, division, sort, clubPageId, onQuery, onDivision, onSort, onBack, onMenu, onChat, onOpen, onAsk }: { query: string; division: string; sort: string; clubPageId: string | null; onQuery: (query: string) => void; onDivision: (division: string) => void; onSort: (sort: string) => void; onBack: () => void; onMenu: () => void; onChat: () => void; onOpen: (id: string) => void; onAsk: (id: string) => void }) {
  const clubPage = clubPageId ? CLUBS.find((club) => club.id === clubPageId) : null;
  if (clubPage) return <ClubDetail club={clubPage} onBack={onBack} onAsk={onAsk} onMenu={onMenu} />;
  const list = CLUBS.filter((club) => {
    const text = `${club.name} ${club.intro ?? ""} ${club.tags.join(" ")} ${club.running.join(" ")} ${club.talking.join(" ")}`.toLowerCase();
    return (division === "전체" || club.division === division) && (!query || text.includes(query.toLowerCase()));
  }).sort((a, b) => sort === "docs" ? b.docs.length - a.docs.length : sort === "size" ? (b.members ?? 0) - (a.members ?? 0) : sort === "name" ? a.name.localeCompare(b.name, "ko") : recentCount(b) - recentCount(a));
  return (
    <>
      <Topbar onMenu={onMenu} title="동아리 탐색" subtitle={`${CLUBS_META.fake ? "가상 데이터 · " : ""}중앙동아리 ${CLUBS.length}곳 · 활동보고서·회의록 ${CLUBS.reduce((sum, club) => sum + club.docs.length, 0)}건 기준`} actions={<button className="btn ghost sm" onClick={onChat}>채팅으로 물어보기</button>} />
      <div className="mp"><div className="mp-in">
        <div className="filterbar"><label className="search"><Search size={14} /><input placeholder="동아리명, 활동 내용, 논의 주제로 검색" value={query} onChange={(event) => onQuery(event.target.value)} /></label><select value={sort} onChange={(event) => onSort(event.target.value)}><option value="recent">최근 활동순</option><option value="docs">근거 자료 많은순</option><option value="size">규모순</option><option value="name">이름순</option></select></div>
        <div className="divchips">{["전체", ...DIVISIONS.filter((item) => CLUBS.some((club) => club.division === item))].map((item) => <button key={item} className="dchip" aria-pressed={division === item} onClick={() => onDivision(item)}>{item}</button>)}</div>
        {list.length ? <div className="clubgrid">{list.map((club) => <ClubCard key={club.id} club={club} onOpen={onOpen} />)}</div> : <div className="mp-empty"><b>조건에 맞는 동아리가 없습니다</b>검색어를 지우거나 분과를 전체로 되돌려 보세요.</div>}
      </div></div>
    </>
  );
}

function ClubCard({ club, onOpen }: { club: Club; onOpen: (id: string) => void }) {
  return (
    <article
      className="ccard"
      role="button"
      tabIndex={0}
      aria-label={`${club.name} 자세히 보기`}
      onClick={() => onOpen(club.id)}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onOpen(club.id);
        }
      }}
    >
      <div className="ch"><div className="avatar pale">{club.name[0]}</div><div><b>{club.name}</b><span>{club.division}{club.members ? ` · 정회원 ${club.members}명` : ""}</span></div>{recentCount(club) >= 8 ? <span className="badge green">활발</span> : null}</div>
      {club.intro ? <p>{club.intro}</p> : null}
      <MiniChart club={club} />
      <div className="tags">{club.tags.slice(0, 4).map((tag) => <span key={tag}>{tag}</span>)}</div>
      <div className="foot"><span>근거 {club.docs.length}건</span><span>최근 {club.docs[0].date}</span><span>마지막 활동 {lastActive(club)}</span></div>
    </article>
  );
}

function ClubDetail({ club, onBack, onAsk, onMenu }: { club: Club; onBack: () => void; onAsk: (id: string) => void; onMenu: () => void }) {
  return (
    <>
      <div className="topbar"><button className="iconbtn mobonly" onClick={onMenu}><Menu size={18} /></button><button className="btn ghost sm" onClick={onBack}>목록</button><div className="who"><div><div className="n">{club.name}</div><div className="s">{club.division}</div></div></div></div>
      <div className="mp"><div className="mp-in"><div className="cd-head"><div className="avatar">{club.name[0]}</div><div><h1>{club.name}</h1>{club.intro ? <p>{club.intro}</p> : null}</div></div><div className="statline">{club.members ? <div><span>정회원</span><b>{club.members}명</b></div> : null}<div><span>12개월 활동</span><b>{totalCount(club)}건</b></div><div><span>활동보고서</span><b>{club.docs.filter((doc) => doc.type === "활동보고서").length}건</b></div><div><span>회의록</span><b>{club.docs.filter((doc) => doc.type === "회의록").length}건</b></div><div><span>마지막 활동</span><b>{lastActive(club)}</b></div></div><div className="cd-grid"><div><div className="box"><h3>최근 12개월 월별 활동 현황</h3><MiniChart club={club} big /></div><div className="box"><h3>근거 자료 {club.docs.length}건</h3>{club.docs.map((doc) => <div className="docrow" key={doc.title}><span className={`badge ${doc.type === "회의록" ? "amber" : "gray"}`}>{doc.type}</span><span>{doc.title}</span><small>{doc.date}</small></div>)}</div>{club.activityFlow?.length ? <div className="box"><h3>최근 활동 흐름</h3><ul className="flow-list">{club.activityFlow.map((flow) => <li key={flow.month}><b>{flow.month}</b>{flow.text}</li>)}</ul></div> : null}{club.aiSummary ? <div className="box"><h3>AI 활동 요약</h3><Tag kind="ai" /><p>{club.aiSummary}</p>{club.aiSummarySources?.length ? <small className="muted">출처 문서: {club.aiSummarySources.join(", ")}</small> : null}</div> : null}</div><div><div className="box"><h3>현재 진행 중인 활동</h3>{club.running.length ? club.running.map((item) => <div className="li" key={item}>{item}</div>) : <div className="muted">최근 2개월 기록 없음</div>}</div><div className="box"><h3>회의록에서 논의 중</h3>{club.talking.map((item) => <div className="li" key={item}>{item}</div>)}</div><div className="box"><h3>연락처</h3><div className="rrow"><span>이메일</span>{club.head?.email ?? "공식 연락처 없음"}</div>{/* 협업 메일 진입점: 백엔드 /api/mail 이 생기면 여기에 버튼을 다시 둔다 (지금은 숨김) */}</div><div className="box"><h3>활동 분야</h3><div className="tags">{club.tags.map((tag) => <span key={tag}>{tag}</span>)}</div><button className="btn ghost sm wide" onClick={() => onAsk(club.id)}>채팅에서 이 동아리로 물어보기</button></div><div className="box"> <h3>창업지원단 연계 가능성</h3> {club.connection ? <div className={`connection-badge conn-${club.connection}`}>{club.connection}</div> : null} {club.connectionReasons?.length ? <ul className="reason-list">{club.connectionReasons.map((reason) => <li key={reason}>{reason}</li>)}</ul> : null} {club.recommendedTypes?.length ? (<><h3>추천 사업 유형</h3><ul className="reason-list">{club.recommendedTypes.map((type) => <li key={type}>{type}</li>)}</ul></>) : null} </div></div></div>
      </div></div>
    </>
  );
}

function MyPageView({ user, tab, setTab, assets, briefs, loading, failed, recent, clubsById, onMenu, onChat, onOpenClub }: { user: UserProfile; tab: MyTab; setTab: (tab: MyTab) => void; assets: Asset[]; briefs: Brief[]; loading: boolean; failed: boolean; recent: string[]; clubsById: Map<string, Club>; onMenu: () => void; onChat: () => void; onOpenClub: (id: string) => void }) {
  const tabs: { key: MyTab; label: string; count: number }[] = [
    { key: "assets", label: "창업지원단 자료", count: assets.length },
    { key: "briefs", label: "활동 브리핑", count: briefs.length },
    { key: "recent", label: "최근 조회한 동아리", count: recent.length },
  ];
  return (
    <>
      <Topbar onMenu={onMenu} title="마이페이지" subtitle={[user.department, [user.name, user.rank].filter(Boolean).join(" ")].filter(Boolean).join(" · ")} actions={<button className="btn ghost sm" onClick={onChat}>채팅으로 돌아가기</button>} />
      <div className="mp"><div className="mp-in"><h1>{tabs.find((item) => item.key === tab)?.label}</h1><p className="sub">저장된 자료와 최근 조회한 동아리를 확인합니다.</p><div className="mtabs" role="tablist">{tabs.map((item) => <button key={item.key} role="tab" aria-selected={tab === item.key} onClick={() => setTab(item.key)}>{item.label}<span>{item.count}</span></button>)}</div>
        {(tab === "assets" || tab === "briefs") && (loading || failed) ? <div className="mp-empty"><b>{failed ? MSG_DISCONNECTED : "불러오는 중..."}</b></div> : null}
        {tab === "assets" && !loading && !failed ? <AssetsTab assets={assets} /> : null}
        {tab === "briefs" && !loading && !failed ? <BriefsTab briefs={briefs} /> : null}
        {tab === "recent" ? <RecentTab recent={recent} clubsById={clubsById} onOpenClub={onOpenClub} /> : null}
      </div></div>
    </>
  );
}


function AssetsTab({ assets }: { assets: Asset[] }) {
  if (!assets.length) return <div className="mp-empty"><b>표시할 창업지원단 자료가 없습니다</b>사업 운영계획서, 결과보고서, 만족도 조사가 적재되면 여기에 보입니다.</div>;
  return <>{assets.map((asset) => <div className="item" key={asset.id}><div className="ih"><b>{asset.event}</b><span className="badge gray">{asset.type}</span><span>{asset.year ?? "-"}</span></div>{asset.gist ? <p>{asset.gist}</p> : null}<div className="facts"><div><span>파일</span>{asset.file}</div></div></div>)}</>;
}

function BriefsTab({ briefs }: { briefs: Brief[] }) {
  if (!briefs.length) return <div className="mp-empty"><b>아직 활동 브리핑이 없습니다</b>동아리 활동보고서와 회의록이 새로 들어오면 여기에 쌓입니다.</div>;
  return <>{briefs.map((brief) => <div className="brief" key={`${brief.club}-${brief.month}`}><b>{brief.club}</b><span>{brief.month.replace("-", ".")}</span><div>{brief.what}</div><small>누적 문서 {brief.from}건에서 {brief.to}건으로 늘었습니다</small></div>)}</>;
}

function RecentTab({ recent, clubsById, onOpenClub }: { recent: string[]; clubsById: Map<string, Club>; onOpenClub: (id: string) => void }) {
  if (!recent.length) return <div className="mp-empty"><b>최근 조회한 동아리가 없습니다</b>채팅에서 동아리 프로필을 열면 여기에 기록됩니다.</div>;
  return <div className="grid3">{recent.map((id) => { const club = clubsById.get(id); return club ? <button className="tile" key={id} onClick={() => onOpenClub(id)}><b>{club.name}</b><span>{club.division}{club.members ? ` · 정회원 ${club.members}명` : ""}</span><span>근거 {club.docs.length}건 · 최근 {club.docs[0].date}</span></button> : null; })}</div>;
}
