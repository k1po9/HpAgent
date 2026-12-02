import { revealConversationReading } from "../mercury/useConversationTransit";
import { AgentIcon, WorkspaceIcon, TasksIcon } from "../spatial/ReviewIcons";
import { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { UserRound, Menu, LogOut } from "lucide-react";
import { useShell, type Screen } from "../../store/shell";
import { useAuth } from "../../store/auth";
import { useWorks } from "../../store/works";
import { useWorkspace } from "../../store/workspace";
import { isTerminalRunStatus, useWorkbench } from "../../store/workbench";
import { ConversationSidebar } from "../ConversationSidebar";
import { ConversationHeader } from "../conversation/ConversationHeader";
import { ChatPane } from "../ChatPane";
import { WorkspaceScreen } from "../workspace/WorkspaceScreen";
import { WorkspaceSidebar } from "../workspace/WorkspaceSidebar";
import { ResourceManager } from "../workspace/ResourceManager";
import { TaskScreen } from "../tasks/TaskScreen";
import { TaskSidebar } from "../tasks/TaskSidebar";
import { TaskEditor } from "../tasks/TaskEditor";
import { TaskInbox } from "../tasks/TaskInbox";
import { TaskButton } from "../ui/TaskControls";
import { useTaskController } from "../tasks/useTaskController";
import { QQBindingPanel } from "../QQBindingPanel";
import { RegistrationQqGate } from "../RegistrationQqGate";
import { ArtifactCreateForm } from "../artifact/ArtifactCreateForm";
import { SaveToWorkspaceDialog as SaveWorkspaceDialog } from "../workspace/SaveToWorkspaceDialog";
import type { SaveSource } from "../workspace/workspaceOperations";
import { InspectorHost } from "./InspectorHost";
import { useInspectorFlow } from "./useInspectorFlow";
import { Surface } from "./Surface";
import { clearSurfaceRetreat } from "../motion/surfaceFeedback";
import { RailTrack } from "./RailTrack";
import { useSpatialFeedback } from "../motion/useSpatialFeedback";
import { useMotionAllowed, useMotionPreference, setMotionPreference } from "../motion/preference";
import { LicenseNotice } from "../identity/LicenseNotice";
import { EntryEffectToggle } from "../entry/EntryEffectToggle";
import { useShellWidth } from "./useShellWidth";

const screens = [
  { id: "ai", label: "AI", icon: AgentIcon, index: "01", code: "MAIN" },
  { id: "workspace", label: "空间", icon: WorkspaceIcon, index: "02", code: "WORKSPACE" },
  { id: "tasks", label: "任务", icon: TasksIcon, index: "03", code: "WORK" },
] as const;
/** Section codes for the canvas status band; decorative, the heading names the page. */
const sectionCodes: Record<Screen, string> = {
  ai: "01 MAIN",
  workspace: "02 WORKSPACE",
  tasks: "03 WORK",
};
export function AppShell() {
  useTaskController();
  const shellRef = useRef<HTMLDivElement>(null);
  const [readingControlsHost, setReadingControlsHost] = useState<HTMLDivElement | null>(null);
  const motion = useMotionAllowed();
  const motionPreference = useMotionPreference();

  const layout = useShellWidth(shellRef);
  const { width } = layout;
  const flow = useInspectorFlow(width < 1280);
  const expanded = flow.expanded;
  const runWidth = useShell((s) => s.runInspectorWidth);
  const route = useShell((s) => s.route);
  useSpatialFeedback(
    shellRef,
    route.screen,
    (root) =>
      root.querySelector(".hp-shell-chat:not([hidden]) .hp-thread__viewport") ??
      root.querySelector("section:not([hidden])"),
    "region",
  );
  const modal = useShell((s) => s.modal);
  const sidebarOpen = useShell((s) => s.sidebarOpen);
  const navigate = useShell((s) => s.navigate);
  const account = useAuth((s) => s.account);
  useEffect(
    () => () => clearSurfaceRetreat(),
    [route.screen, route.conversationId, account?.account_id],
  );
  const identities = useAuth((s) => s.identities);
  const justRegistered = useAuth((s) => s.justRegistered);
  const check = useAuth((s) => s.check);
  const dismissHint = useAuth((s) => s.dismissRegistrationHint);
  const conversations = useWorkbench((s) => s.conversations);
  const hasMoreConversations = useWorkbench((s) => s.hasMoreConversations);
  const loadingMoreConversations = useWorkbench((s) => s.loadingMoreConversations);
  const conversationsError = useWorkbench((s) => s.conversationsError);
  const pendingRoute = useShell((s) => s.pendingRoute);
  const pendingResourceChange = useShell((s) => s.pendingResourceChange);
  const pendingDirectoryChange = useShell((s) => s.pendingDirectoryChange);
  const pendingReason = useShell((s) => s.pendingRouteReason);
  const loading = useWorkbench((s) => s.loadingConversations);
  const creating = useWorkbench((s) => s.creatingConversation);
  const conversationId = useWorkbench((s) => s.activeConversationId);
  const loadedMessages = useWorkbench((s) => s.messages.length);
  // Signal lamp facts: a live Run as the store reports it, or a degraded feed. Nothing inferred.
  const runLive = useWorkbench((s) =>
    Boolean(s.activeRun && !isTerminalRunStatus(s.activeRun.status)),
  );
  const feedDegraded = useWorkbench((s) => s.degraded);
  // Loaded counts only: neither is a server total.
  const loadedEntries = useWorkspace((s) => Math.max(0, (s.tree?.nodes.length ?? 1) - 1));
  const loadedWorks = useWorks((s) => s.items.length);
  const [refresh, setRefresh] = useState(0);
  const [notice, setNotice] = useState("");
  const [startBinding, setStartBinding] = useState(false);
  const [saveSource, setSaveSource] = useState<SaveSource | null>(null);
  const [savedNode, setSavedNode] = useState<{ nodeId: string; parentId: string } | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  useEffect(() => {
    const restore = () =>
      useShell.getState().restore(window.location.hash, {
        conversationId: useWorkbench.getState().activeConversationId ?? undefined,
        artifactId:
          useShell.getState().route.inspector?.kind === "artifact"
            ? useShell.getState().route.inspector?.objectId
            : undefined,
        runId:
          useShell.getState().route.inspector?.kind === "run"
            ? useShell.getState().route.inspector?.objectId
            : undefined,
      });
    restore();
    window.addEventListener("hashchange", restore);
    window.addEventListener("popstate", restore);
    void useWorkbench.getState().loadConversations();
    return () => {
      window.removeEventListener("hashchange", restore);
      window.removeEventListener("popstate", restore);
    };
  }, []);
  useEffect(() => {
    if (route.screen !== "ai") {
      if (
        useWorkbench.getState().creatingConversation &&
        !useWorkbench.getState().activeConversationId
      )
        useWorkbench.getState().leaveConversation();
      return;
    }
    if (route.conversationId) void useWorkbench.getState().selectConversation(route.conversationId);
    else if (useWorkbench.getState().activeConversationId)
      useWorkbench.getState().leaveConversation();
  }, [route.screen, route.conversationId]);
  const saveFile = useCallback(
    (file: { file_id: string; file_name: string }) => setSaveSource(file),
    [],
  );
  function go(screen: Screen) {
    if (screen === useShell.getState().route.screen) {
      useShell.setState({ sidebarOpen: false });
      return;
    }
    navigate({
      ...useShell.getState().pages[screen],
      screen,
      ...(screen === "ai" && conversationId ? { conversationId } : {}),
    });
  }
  const sidebar =
    route.screen === "ai" ? (
      <ConversationSidebar
        conversations={conversations}
        activeConversationId={conversationId}
        loading={loading}
        creating={creating}
        onSelect={(id) => {
          const current = useShell.getState().route;
          const sameConversationRoute = current.screen === "ai" && current.conversationId === id;
          const accepted = navigate({ screen: "ai", conversationId: id });
          if (accepted && sameConversationRoute) revealConversationReading(id);
          // A failed load clears the active ID, but leaves this route selected.
          // The store still deduplicates re-selection while loading or ready.
          if (sameConversationRoute) void useWorkbench.getState().selectConversation(id);
        }}
        hasMore={hasMoreConversations}
        loadingMore={loadingMoreConversations}
        error={conversationsError}
        onLoadMore={() => void useWorkbench.getState().loadMoreConversations()}
        onRefresh={() => void useWorkbench.getState().loadConversations()}
        onCreate={() => navigate({ screen: "ai" })}
      />
    ) : route.screen === "workspace" ? (
      <WorkspaceSidebar />
    ) : (
      <TaskSidebar />
    );
  const collapsed =
    width < 960 ||
    width <
      layout.rail +
        layout.sidebar +
        layout.canvasMin +
        (flow.occupies && width >= 1280
          ? flow.kind === "run"
            ? Math.min(
                runWidth,
                Math.max(360, width - layout.rail - layout.canvasMin - layout.layoutGap),
              )
            : expanded
              ? layout.inspectorExpanded
              : layout.inspector
          : 0) +
        layout.layoutGap;
  return (
    <div
      ref={shellRef}
      style={{ "--hp-run-inspector-width": `${runWidth}px` } as CSSProperties}
      data-spatial-motion={motion ? "enabled" : "reduced"}
      data-theme="dossier"
      data-screen={route.screen}
      className={`hp-shell ${flow.occupies ? "hp-shell--inspecting" : ""} ${collapsed ? "hp-shell--sidebar-collapsed" : ""}`}
    >
      <div className="hp-rail">
        <span className="hp-brand" aria-label="HpAgent">
          <span className="hp-brand-symbol" aria-hidden="true">
            Hp
          </span>
          <span className="hp-brand-wordmark" aria-hidden="true">
            <span className="hp-brand-accent">HP</span>
            <span className="hp-brand-name">AGENT</span>
          </span>
          <span className="hp-brand-lockup" aria-hidden="true">
            <b>HPAGENT</b>
            <span>SYNTHESIZE</span>
            <span>INFORMATION</span>
          </span>
        </span>
        <nav aria-label="主导航">
          <RailTrack screen={route.screen} />
          {screens.map(({ id, label, icon: Icon, index, code }) => (
            <button
              key={id}
              aria-label={label}
              title={label}
              aria-current={route.screen === id ? "page" : undefined}
              onClick={() => go(id)}
            >
              <span className="hp-rail-index" aria-hidden="true">
                {index}
              </span>
              <Icon aria-hidden="true" />
              <span className="hp-rail-code" aria-hidden="true">
                {code}
              </span>
              <span className="hp-rail-label">{label}</span>
            </button>
          ))}
        </nav>
        <div className="hp-rail-footer">
          <EntryEffectToggle />
          <button
            className="hp-account-button"
            title="账户设置"
            aria-label="账户设置"
            onClick={() => useShell.setState({ modal: "account", sidebarOpen: false })}
          >
            <UserRound aria-hidden="true" />
          </button>
        </div>
      </div>
      <Surface
        title="上下文导航"
        className={`hp-context-sidebar ${collapsed ? "hp-sidebar-drawer" : ""}`}
        motion="none"
        modal={collapsed}
        active={!collapsed || sidebarOpen}
        dismissible={collapsed}
        onClose={() => useShell.setState({ sidebarOpen: false })}
      >
        {sidebar}
      </Surface>
      <main className="hp-main-canvas">
        <header className="hp-canvas-header">
          <button
            className="hp-sidebar-toggle"
            title="打开侧栏"
            aria-label="打开侧栏"
            onClick={() => useShell.setState({ sidebarOpen: true })}
          >
            <Menu aria-hidden="true" />
          </button>
          <div className="hp-canvas-heading">
            <span className="hp-page-context">
              <span className="hp-section-code" aria-hidden="true">
                {sectionCodes[route.screen]}
              </span>
              {route.screen === "ai"
                ? "AI 工作空间"
                : route.screen === "workspace"
                  ? "文件与资料"
                  : "任务与执行"}
            </span>
            <ConversationHeader
              active={route.screen === "ai"}
              fallbackTitle={
                conversations.find((c) => c.conversation_id === conversationId)?.title || "AI"
              }
            />
            {route.screen !== "ai" && (
              <h1 id="canvas-title" tabIndex={-1}>
                {route.screen === "tasks"
                  ? "任务中心"
                  : screens.find((s) => s.id === route.screen)?.label}
              </h1>
            )}
          </div>
          {route.screen === "ai" && conversationId ? (
            <span className="hp-running-meta" aria-hidden="true">
              {feedDegraded ? (
                <i className="hp-signal-lamp" data-state="sync">
                  SYNC
                </i>
              ) : runLive ? (
                <i className="hp-signal-lamp" data-state="live">
                  LIVE
                </i>
              ) : null}
              <span>REC</span>
              <b>{String(loadedMessages).padStart(3, "0")}</b>
              <span>LOADED</span>
            </span>
          ) : route.screen !== "ai" ? (
            <span className="hp-running-meta" aria-hidden="true">
              <span>{route.screen === "workspace" ? "SPECIMENS" : "COMMISSIONS"}</span>
              <b>
                {String(route.screen === "workspace" ? loadedEntries : loadedWorks).padStart(
                  3,
                  "0",
                )}
              </b>
              <span>LOADED</span>
            </span>
          ) : null}
          <div
            ref={setReadingControlsHost}
            className="hp-reading-controls"
            hidden={route.screen !== "ai"}
          />
        </header>
        {notice && (
          <p role="status">
            {notice}{" "}
            {savedNode && (
              <button
                onClick={() =>
                  navigate({
                    screen: "workspace",
                    directoryId: savedNode.parentId,
                    inspector: { kind: "file", objectId: savedNode.nodeId },
                  })
                }
              >
                打开空间
              </button>
            )}
          </p>
        )}
        <section hidden={route.screen !== "ai"} className="hp-shell-chat" aria-label="对话页面">
          {route.screen === "ai" && route.conversationId && !conversationId && !loading ? (
            <div role="alert">
              <p>{useWorkbench.getState().error ?? "对象不可用。"}</p>
              <button
                onClick={() =>
                  void useWorkbench.getState().selectConversation(route.conversationId!)
                }
              >
                重试对话
              </button>
              <button onClick={() => navigate({ screen: "ai" })}>返回新对话</button>
            </div>
          ) : (
            <ChatPane
              onSaveFile={saveFile}
              resourceRefresh={refresh}
              readingControlsHost={readingControlsHost}
            />
          )}
        </section>
        <section
          hidden={route.screen !== "workspace"}
          className="hp-screen-scroll"
          aria-label="空间页面"
        >
          {route.screen === "workspace" && <WorkspaceScreen />}
        </section>
        <section
          hidden={route.screen !== "tasks"}
          className="hp-screen-scroll"
          aria-label="任务页面"
        >
          {route.screen === "tasks" && <TaskScreen />}
        </section>
      </main>
      <InspectorHost
        flow={flow}
        compact={width < 1280}
        onSaveFile={saveFile}
        onSaveHtml={setSaveSource}
      />
      {modal === "task-create" && <TaskEditor onClose={() => useShell.setState({ modal: null })} />}
      {modal === "task-inbox" && <TaskInbox onClose={() => useShell.setState({ modal: null })} />}
      {((pendingRoute && pendingReason === "directory") || pendingDirectoryChange) && (
        <Surface
          title="放弃未提交的目录名称？"
          motion="elevate"
          onClose={() => useShell.setState({ pendingRoute: null, pendingDirectoryChange: null })}
        >
          <p>目录名称尚未保存。已提交的创建请求仍会继续处理。</p>
          <button
            onClick={() => useShell.setState({ pendingRoute: null, pendingDirectoryChange: null })}
          >
            继续编辑
          </button>
          <button
            onClick={() => {
              const discard = useShell.getState().dirtyDirectoryEditor;
              useShell.setState({
                dirtyDirectoryEditor: null,
                pendingRoute: null,
                pendingDirectoryChange: null,
              });
              discard?.();
              if (pendingDirectoryChange) pendingDirectoryChange();
              else if (pendingRoute) useShell.getState().navigate(pendingRoute);
            }}
          >
            放弃目录名称并继续
          </button>
        </Surface>
      )}
      {pendingRoute && pendingReason === "tasks" && (
        <Surface
          className="hp-object-operation hp-task-operation hp-lobe-scope"
          motion="elevate"
          title="放弃未提交的任务草稿？"
          onClose={() => useShell.setState({ pendingRoute: null })}
        >
          <p>草稿尚未提交，切换将丢弃修改。</p>
          <TaskButton onClick={() => useShell.setState({ pendingRoute: null })}>
            继续编辑
          </TaskButton>
          <TaskButton
            danger
            onClick={() => {
              useShell.setState({ dirtyTaskEditor: null });
              useShell.getState().navigate(pendingRoute);
            }}
          >
            放弃草稿并继续
          </TaskButton>
        </Surface>
      )}
      {((pendingRoute && pendingReason === "resources") || pendingResourceChange) && (
        <Surface
          className="hp-object-operation"
          motion="elevate"
          title="放弃未提交的权限编辑？"
          onClose={() => useShell.setState({ pendingRoute: null, pendingResourceChange: null })}
        >
          <p>尚未提交的权限选择会丢弃，已生效授权不受影响。</p>
          <button
            onClick={() => useShell.setState({ pendingRoute: null, pendingResourceChange: null })}
          >
            继续编辑
          </button>
          <button
            onClick={() => {
              useShell.setState({
                dirtyResourceEditor: null,
                pendingRoute: null,
                pendingResourceChange: null,
              });
              if (pendingResourceChange) pendingResourceChange();
              else if (pendingRoute) useShell.getState().navigate(pendingRoute);
            }}
          >
            放弃编辑并继续
          </button>
        </Surface>
      )}
      {pendingRoute && pendingReason === "attachments" && (
        <Surface
          motion="elevate"
          title="放弃本轮附件？"
          onClose={() => useShell.setState({ pendingRoute: null })}
        >
          <p>切换对话将放弃本轮待发送附件。已有文件只取消选择。</p>
          <button onClick={() => useShell.setState({ pendingRoute: null })}>继续当前对话</button>
          <button
            onClick={() => {
              const state = useWorkbench.getState();
              const target = pendingRoute;
              useShell.setState({ pendingRoute: null });
              void Promise.all(
                state.attachments.map((a) => state.removeAttachment(a.localId)),
              ).then(() => {
                if (alive.current) useShell.getState().navigate(target);
              });
            }}
          >
            放弃本轮附件并切换
          </button>
        </Surface>
      )}
      {modal === "account" && (
        <Surface
          motion="elevate"
          title="账户设置"
          className="hp-account-settings"
          onClose={() => useShell.setState({ modal: null })}
        >
          <section className="hp-account-identity" aria-label="登录身份">
            <div className="hp-account-avatar">
              <UserRound size={28} aria-hidden="true" />
            </div>
            <div>
              <span>登录身份</span>
              <h3>{identities?.web?.username ?? account?.account_id}</h3>
            </div>
          </section>
          <QQBindingPanel
            qq={identities?.qq}
            onCompleted={() => check()}
            startRequested={startBinding}
          />
          <label className="hp-motion-setting">
            <input
              type="checkbox"
              checked={motionPreference === "reduce"}
              onChange={(e) => setMotionPreference(e.target.checked ? "reduce" : "system")}
            />
            减少动态效果
            <small>系统减动设置始终优先</small>
          </label>
          <LicenseNotice />
          <footer className="hp-account-footer">
            <button
              className="hp-account-signout"
              onClick={() => {
                void useAuth
                  .getState()
                  .signOut()
                  .catch(() => {
                    /* Local session is already disposed; /me will verify on next entry. */
                  });
              }}
            >
              <LogOut size={16} aria-hidden="true" />
              退出登录
            </button>
          </footer>
        </Surface>
      )}
      {modal === "artifact-create" && (
        <Surface
          motion="elevate"
          title="从回复生成 HTML"
          onClose={() => useShell.setState({ modal: null })}
        >
          <ArtifactCreateForm />
        </Surface>
      )}
      {modal === "resources" && (
        <Surface
          motion="elevate"
          title="当前对话资料"
          onClose={() => {
            if (useShell.getState().dirtyResourceEditor) {
              useShell.getState().navigate(useShell.getState().route);
              return;
            }
            useShell.setState({ modal: null });
            setRefresh((v) => v + 1);
          }}
        >
          <ResourceManager
            initialSubject={
              conversationId
                ? {
                    kind: "conversation",
                    id: conversationId,
                    title:
                      conversations.find((c) => c.conversation_id === conversationId)?.title ??
                      "当前对话",
                  }
                : undefined
            }
          />
        </Surface>
      )}
      <RegistrationQqGate
        open={justRegistered && !identities?.qq.bound}
        onBind={() => {
          dismissHint();
          setStartBinding(true);
          useShell.setState({ modal: "account" });
        }}
        onSkip={dismissHint}
      />
      {saveSource && (
        <SaveWorkspaceDialog
          taskUi={route.screen === "tasks"}
          file={saveSource}
          onClose={() => setSaveSource(null)}
          onSaved={(operation) => {
            if (alive.current) {
              setRefresh((v) => v + 1);
              setNotice(
                !(operation.source instanceof File) && "html" in operation.source
                  ? `源码副本已保存到空间：${operation.name}${operation.source.version ? `（v${operation.source.version}）` : ""}`
                  : "已保存到空间。",
              );
              if (operation.nodeId)
                setSavedNode({ nodeId: operation.nodeId, parentId: operation.parentId });
            }
          }}
        />
      )}
    </div>
  );
}
