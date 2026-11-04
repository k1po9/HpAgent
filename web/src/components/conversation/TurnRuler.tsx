import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type RefObject,
} from "react";
import type { HpMessage } from "../../api/types";

const pad = (n: number) => String(n).padStart(2, "0");

/**
 * The dossier's edge ruler: one tick per loaded message, a marker on the one being read.
 *
 * It only knows what is loaded. It never claims the conversation's full length, never
 * loads history, and a live tick reflects the active Run the store already reports.
 * Navigation is a scroll of the existing viewport; reading anchors follow from its
 * own scroll handler, exactly as for a manual scroll.
 */
export function TurnRuler({
  messages,
  viewport,
  liveRunId,
  hasMore,
}: {
  messages: HpMessage[];
  viewport: RefObject<HTMLDivElement | null>;
  liveRunId: string | null;
  hasMore: boolean;
}) {
  const [current, setCurrent] = useState<string | null>(null);
  const [focusIndex, setFocusIndex] = useState(-1);
  const list = useRef<HTMLOListElement>(null);

  useEffect(() => {
    const el = viewport.current;
    if (!el) return;
    let frame = 0;
    const measure = () => {
      frame = 0;
      if (el.closest("[hidden], [inert]")) return;
      const top = el.getBoundingClientRect().top + el.clientHeight * 0.3;
      const rendered = Array.from(el.querySelectorAll<HTMLElement>("[data-message-id]"));
      // The last message starting above the reading line is the one being read.
      let id: string | null = rendered[0]?.dataset.messageId ?? null;
      for (const node of rendered) {
        if (node.getBoundingClientRect().top <= top) id = node.dataset.messageId ?? id;
        else break;
      }
      if (el.scrollHeight - el.scrollTop - el.clientHeight < 8)
        id = rendered.at(-1)?.dataset.messageId ?? id;
      setCurrent(id);
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(measure);
    };
    schedule();
    el.addEventListener("scroll", schedule, { passive: true });
    return () => {
      el.removeEventListener("scroll", schedule);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [viewport, messages]);

  if (messages.length < 2) return null;
  const currentIndex = Math.max(
    0,
    messages.findIndex((m) => m.message_id === current),
  );
  const rovingIndex = focusIndex >= 0 && focusIndex < messages.length ? focusIndex : currentIndex;

  const jump = (message: HpMessage) => {
    const el = viewport.current;
    const target = el?.querySelector<HTMLElement>(
      `[data-message-id="${CSS.escape(message.message_id)}"]`,
    );
    if (!el || !target) return;
    el.scrollBy({ top: target.getBoundingClientRect().top - el.getBoundingClientRect().top - 16 });
  };
  const onKeyDown = (event: KeyboardEvent<HTMLOListElement>) => {
    const step =
      event.key === "ArrowDown"
        ? 1
        : event.key === "ArrowUp"
          ? -1
          : event.key === "End"
            ? 1e6
            : event.key === "Home"
              ? -1e6
              : 0;
    if (!step) return;
    event.preventDefault();
    const next = Math.min(messages.length - 1, Math.max(0, rovingIndex + step));
    setFocusIndex(next);
    list.current?.querySelectorAll<HTMLButtonElement>("button")[next]?.focus();
  };

  return (
    <nav
      className="hp-turn-ruler"
      aria-label="卷宗刻度"
      style={{ "--turns": messages.length } as CSSProperties}
    >
      <span className="hp-turn-ruler__head" aria-hidden="true">
        <b>{pad(currentIndex + 1)}</b>
        <span>
          / {pad(messages.length)}
          {hasMore ? "+" : ""}
        </span>
      </span>
      <ol ref={list} onKeyDown={onKeyDown} onBlur={() => setFocusIndex(-1)}>
        {messages.map((message, index) => {
          const live =
            message.role === "assistant" &&
            Boolean(liveRunId) &&
            message.produced_by_run_id === liveRunId;
          return (
            <li key={message.message_id}>
              <button
                type="button"
                tabIndex={index === rovingIndex ? 0 : -1}
                data-role={message.role}
                data-current={message.message_id === current || undefined}
                data-live={live || undefined}
                aria-current={message.message_id === current ? "location" : undefined}
                aria-label={`第 ${index + 1} 条已加载记录 · ${message.role === "user" ? "你" : "HpAgent"}${live ? " · 执行中" : ""}`}
                title={`${pad(index + 1)} · ${message.role === "user" ? "你" : "HpAgent"}`}
                onClick={() => jump(message)}
              >
                <i aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ol>
      <span className="hp-turn-ruler__foot" aria-hidden="true">
        TURNS
      </span>
    </nav>
  );
}
