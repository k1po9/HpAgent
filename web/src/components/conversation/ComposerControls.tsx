import { useRef, useState } from "react";
import { Popover, Segmented } from "@lobehub/ui";
import { Files } from "lucide-react";
import type { HpFile } from "../../api/types";

export type AgentStrategyValue = "react" | "plan_and_execute";

/**
 * Fast/deep switch on the composer slab. The orange indicator slides; the slab never resizes.
 * The group carries the accessible name the native select used to carry.
 */
export function StrategySwitch({
  value,
  deepAvailable,
  disabled,
  onChange,
}: {
  value: AgentStrategyValue;
  deepAvailable: boolean;
  disabled: boolean;
  onChange: (value: AgentStrategyValue) => void;
}) {
  return (
    <div className="hp-strategy" role="group" aria-label="执行模式" data-mode={value}>
      <Segmented<AgentStrategyValue>
        size="small"
        value={value}
        disabled={disabled}
        onChange={(next) => {
          if (next === "react" || next === "plan_and_execute") onChange(next);
        }}
        classNames={{
          root: "hp-strategy__root",
          item: "hp-strategy__item",
          indicator: "hp-strategy__indicator",
        }}
        options={[
          { value: "react", label: "快速" },
          ...(deepAvailable ? [{ value: "plan_and_execute" as const, label: "深度" }] : []),
        ]}
      />
    </div>
  );
}

/**
 * Existing files, drawn out of the slab as an index sheet. Opening prepares the conversation
 * first (the same `ensure` the old disclosure used) and only then lists candidates.
 */
export function FileCandidatePicker({
  files,
  hasMore,
  loading,
  error,
  isDisabled,
  onOpen,
  onRetry,
  onMore,
  onSelect,
}: {
  files: HpFile[];
  hasMore: boolean;
  loading: boolean;
  error: string | null;
  isDisabled: (file: HpFile) => boolean;
  onOpen: () => void;
  onRetry: () => void;
  onMore: () => void;
  onSelect: (file: HpFile) => void;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const content = (
    <div className="hp-file-sheet" role="group" aria-label="已有文件">
      <div className="hp-file-sheet__head" aria-hidden="true">
        <b>FILES</b>
        <span>
          {String(files.length).padStart(2, "0")}
          {hasMore ? "+" : ""} LOADED
        </span>
      </div>
      {loading && (
        <p className="hp-file-sheet__note" role="status">
          正在加载文件…
        </p>
      )}
      {error && (
        <p className="hp-file-sheet__note" role="alert">
          {error}
          <button type="button" onClick={onRetry}>
            重试
          </button>
        </p>
      )}
      {!loading && !error && files.length === 0 && (
        <p className="hp-file-sheet__note">此对话还没有可选择的文件。</p>
      )}
      <ol className="hp-file-sheet__list">
        {files.map((file, index) => (
          <li key={file.file_id}>
            <button
              type="button"
              disabled={isDisabled(file)}
              onClick={() => onSelect(file)}
              aria-label={`${file.file_name} · ${file.purpose === "output" ? "已发布输出" : "历史附件"}`}
            >
              <span className="hp-file-sheet__index" aria-hidden="true">
                {String(index + 1).padStart(2, "0")}
              </span>
              <span className="hp-file-sheet__name">{file.file_name}</span>
              <span className="hp-file-sheet__kind" aria-hidden="true">
                {file.purpose === "output" ? "OUTPUT" : "ATTACH"}
              </span>
            </button>
          </li>
        ))}
      </ol>
      {hasMore ? (
        <button type="button" className="hp-file-sheet__more" disabled={loading} onClick={onMore}>
          更多文件
        </button>
      ) : null}
    </div>
  );
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) onOpen();
      }}
      trigger="click"
      placement="topLeft"
      nativeButton
      content={content}
      classNames={{ content: "hp-file-sheet-popup", root: "hp-file-sheet-root" }}
      // Drawn out of the whole slab's top edge, so it never covers the text being written.
      positionerProps={{
        anchor: () => trigger.current?.closest(".hp-composer") ?? trigger.current,
        sideOffset: 18,
        align: "start",
      }}
    >
      <button
        ref={trigger}
        type="button"
        className="hp-composer__tool hp-file-trigger"
        aria-label="选择已有文件"
        aria-expanded={open}
        data-open={open || undefined}
      >
        <Files size={16} aria-hidden="true" />
        <span>选择已有文件</span>
      </button>
    </Popover>
  );
}
