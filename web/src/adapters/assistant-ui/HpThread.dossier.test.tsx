import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { HpMessage } from "../../api/types";
import { useConversationUi } from "../../store/conversationUi";
import { HpThread } from "./HpThread";

const props = {
  activeRun: null,
  attachments: [],
  fileUploadEnabled: false,
  sendDisabled: false,
  onFilesSelected: vi.fn(),
  onRemoveAttachment: vi.fn(),
  onCancel: vi.fn(),
  onSend: vi.fn(),
};
const message = (id: string, role: HpMessage["role"], status: HpMessage["status"]): HpMessage => ({
  message_id: id,
  conversation_id: "c",
  role,
  status,
  content: status === "pending" ? null : id,
  sequence: Number(id.slice(1)),
  created_at: "2026-11-03T08:00:00Z",
  completed_at: null,
  client_request_id: null,
  produced_by_run_id: null,
  files: [],
});

let observed: Array<{ callback: ResizeObserverCallback; target?: Element }> = [];
const Original = window.ResizeObserver;
beforeEach(() => {
  useConversationUi.getState().reset();
  observed = [];
  window.ResizeObserver = class {
    entry: { callback: ResizeObserverCallback; target?: Element };
    constructor(callback: ResizeObserverCallback) {
      this.entry = { callback };
      observed.push(this.entry);
    }
    observe(target: Element) {
      this.entry.target = target;
    }
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});
afterEach(() => {
  cleanup();
  window.ResizeObserver = Original;
});

it("marks only pending records for the live cursor", () => {
  const { container } = render(
    <HpThread
      {...props}
      conversationKey="a:c"
      messages={[message("m1", "user", "completed"), message("m2", "assistant", "pending")]}
    />,
  );
  expect(container.querySelector('[data-message-id="m1"]')).toHaveAttribute(
    "data-status",
    "completed",
  );
  expect(container.querySelector('[data-message-id="m2"]')).toHaveAttribute(
    "data-status",
    "pending",
  );
});

function growComposer(form: HTMLFormElement, height: number) {
  vi.spyOn(form, "getBoundingClientRect").mockReturnValue({ height } as DOMRect);
  const entry = observed.find((o) => o.target === form)!;
  act(() => entry.callback([], {} as ResizeObserver));
}

it("re-pins a taller composer only for a reader who was at the bottom", () => {
  const { container } = render(
    <HpThread {...props} conversationKey="a:c" messages={[message("m1", "user", "completed")]} />,
  );
  const viewport = container.querySelector<HTMLElement>(".hp-thread__viewport")!;
  const form = container.querySelector<HTMLFormElement>(".hp-composer")!;
  Object.defineProperty(viewport, "scrollHeight", { configurable: true, value: 900 });

  viewport.scrollTop = 100;
  growComposer(form, 120);
  expect(viewport.scrollTop).toBe(900);

  useConversationUi.getState().update("a:c", { atBottom: false });
  viewport.scrollTop = 100;
  growComposer(form, 180);
  expect(viewport.scrollTop).toBe(100);
});
