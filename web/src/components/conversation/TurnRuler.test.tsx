import { createRef } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { HpMessage } from "../../api/types";
import { TurnRuler } from "./TurnRuler";

const message = (id: string, role: "user" | "assistant", run: string | null = null): HpMessage => ({
  message_id: id,
  conversation_id: "c1",
  role,
  status: run ? "pending" : "completed",
  content: run ? null : id,
  sequence: Number(id.slice(1)),
  client_request_id: null,
  produced_by_run_id: run,
  created_at: "2026-11-03T08:00:00Z",
  completed_at: null,
});

function setup(messages: HpMessage[], liveRunId: string | null = null) {
  const viewport = createRef<HTMLDivElement>();
  const scrollBy = vi.fn();
  const utils = render(
    <>
      <div ref={viewport} data-testid="viewport">
        {messages.map((m) => (
          <div key={m.message_id} data-message-id={m.message_id} />
        ))}
      </div>
      <TurnRuler messages={messages} viewport={viewport} liveRunId={liveRunId} hasMore />
    </>,
  );
  viewport.current!.scrollBy = scrollBy as unknown as HTMLElement["scrollBy"];
  return { ...utils, scrollBy };
}

it("renders nothing for a single entry", () => {
  setup([message("m1", "user")]);
  expect(screen.queryByRole("navigation", { name: "卷宗刻度" })).toBeNull();
});

it("marks only the live run's reply and says the loaded page may be partial", () => {
  setup([message("m1", "user"), message("m2", "assistant", "run-1")], "run-1");
  const live = screen.getByRole("button", { name: "第 2 条已加载记录 · HpAgent · 执行中" });
  expect(live).toHaveAttribute("data-live");
  expect(screen.getByRole("button", { name: "第 1 条已加载记录 · 你" })).not.toHaveAttribute(
    "data-live",
  );
  expect(screen.getByRole("navigation", { name: "卷宗刻度" })).toHaveTextContent("/ 02+");
});

it("keeps one tab stop, moves with arrows and scrolls the existing viewport on activation", () => {
  const { scrollBy } = setup([
    message("m1", "user"),
    message("m2", "assistant"),
    message("m3", "user"),
  ]);
  const buttons = screen.getAllByRole("button");
  expect(buttons.filter((b) => b.tabIndex === 0)).toHaveLength(1);
  buttons[0]!.focus();
  fireEvent.keyDown(buttons[0]!, { key: "ArrowDown" });
  expect(buttons[1]).toHaveFocus();
  fireEvent.keyDown(buttons[1]!, { key: "End" });
  expect(buttons[2]).toHaveFocus();
  fireEvent.keyDown(buttons[2]!, { key: "Home" });
  expect(buttons[0]).toHaveFocus();
  fireEvent.click(buttons[2]!);
  expect(scrollBy).toHaveBeenCalledTimes(1);
});
