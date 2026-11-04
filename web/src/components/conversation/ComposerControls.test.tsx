import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { HpFile } from "../../api/types";
import { render } from "../../test/renderWithLobe";
import { FileCandidatePicker, StrategySwitch } from "./ComposerControls";

afterEach(cleanup);

it("keeps the strategy group's name, switches by click and hides deep when unavailable", () => {
  const onChange = vi.fn();
  const view = render(
    <StrategySwitch value="react" deepAvailable disabled={false} onChange={onChange} />,
  );
  expect(screen.getByRole("group", { name: "执行模式" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "深度" }));
  expect(onChange).toHaveBeenCalledWith("plan_and_execute");

  view.rerender(
    <StrategySwitch value="react" deepAvailable={false} disabled={false} onChange={onChange} />,
  );
  expect(screen.queryByRole("button", { name: "深度" })).toBeNull();
});

it("does not change strategy while locked", () => {
  const onChange = vi.fn();
  render(<StrategySwitch value="react" deepAvailable disabled onChange={onChange} />);
  fireEvent.click(screen.getByRole("button", { name: "深度" }));
  expect(onChange).not.toHaveBeenCalled();
});

const file = (id: string, purpose: HpFile["purpose"]): HpFile =>
  ({ file_id: id, file_name: `${id}.md`, purpose }) as HpFile;

it("prepares on open, lists candidates and honours the per-file disabled rule", async () => {
  const onOpen = vi.fn();
  const onSelect = vi.fn();
  render(
    <FileCandidatePicker
      files={[file("a", "output"), file("b", "input")]}
      hasMore
      loading={false}
      error={null}
      isDisabled={(f) => f.file_id === "b"}
      onOpen={onOpen}
      onRetry={vi.fn()}
      onMore={vi.fn()}
      onSelect={onSelect}
    />,
  );
  const trigger = screen.getByRole("button", { name: "选择已有文件" });
  expect(trigger).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(trigger);
  expect(onOpen).toHaveBeenCalledTimes(1);
  expect(trigger).toHaveAttribute("aria-expanded", "true");

  const usable = await screen.findByRole("button", { name: "a.md · 已发布输出" });
  expect(screen.getByRole("button", { name: "b.md · 历史附件" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "更多文件" })).toBeEnabled();
  fireEvent.click(usable);
  expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ file_id: "a" }));
});

it("offers a retry when candidates fail to load", async () => {
  const onRetry = vi.fn();
  render(
    <FileCandidatePicker
      files={[]}
      hasMore={false}
      loading={false}
      error="文件加载失败"
      isDisabled={() => false}
      onOpen={vi.fn()}
      onRetry={onRetry}
      onMore={vi.fn()}
      onSelect={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "选择已有文件" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("文件加载失败");
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  expect(onRetry).toHaveBeenCalledTimes(1);
});
