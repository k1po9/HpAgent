"""离线解析 SSE 字节并消费 Run 事件；区分 Chat 快照恢复与 Work 游标续读。"""
import codecs
import json


class Parser:
    """保留跨块 UTF-8 解码状态与未完成帧；不建立 HTTP 连接。"""

    def __init__(self):
        """初始化增量解码器和文本尾部；无外部资源。"""
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.tail = ""

    def push(self, data):
        """输入任意字节块，返回完整 JSON 事件列表；非法 UTF-8/JSON 抛解析错误。

        教学帧使用 LF；本例只保留 data 字段，生产解析器还提供 id/event 字段。
        """
        self.tail += self.decoder.decode(data)
        blocks = self.tail.split("\n\n")
        self.tail = blocks.pop()
        result = []
        for block in blocks:
            lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
            if lines:
                result.append(json.loads("\n".join(lines)))
        return result


class Feed:
    """单 Run 在线序列模型；首个序号建立基线，降级后只允许显式查询恢复显示。"""

    def __init__(self):
        """创建空去重表和乱序缓冲；degraded 与 ended 是展示控制状态。"""
        self.seen, self.pending = set(), {}
        self.stream, self.next_seq = None, None
        self.text, self.degraded, self.ended = "", False, False

    def accept(self, event):
        """消费事件并修改展示文本；重复忽略、序列断层降级，不抛预期业务异常。"""
        if self.degraded or self.ended or event["id"] in self.seen:
            return
        self.seen.add(event["id"])
        if event["type"] == "terminal":
            # 生产终态由已提交快照支持；此处假设输入已完成这个服务端核验。
            self.text, self.ended = event["content"], True
            return
        stream, seq = event["stream"], event["seq"]
        if self.stream is None:
            self.stream, self.next_seq = stream, seq
        if stream != self.stream:
            self.degraded = True
            return
        if seq < self.next_seq:
            return
        if seq > self.next_seq:
            if seq - self.next_seq > 16 or seq in self.pending:
                self.degraded = True
                return
            self.pending[seq] = event
            return
        self.text += event["content"]
        self.next_seq += 1
        while self.next_seq in self.pending:
            self.text += self.pending.pop(self.next_seq)["content"]
            self.next_seq += 1

    def recover(self, snapshot):
        """模拟权威 GET 替换显示；不复活已经降级的增量连接。"""
        self.text = snapshot["content"]
        self.ended = snapshot["status"] in {"succeeded", "failed", "cancelled"}


def event(identity, seq, text, stream="s1"):
    """生成合成 delta；返回新字典，不写状态。字段名简化自生产信封。"""
    return {"id": identity, "type": "delta", "stream": stream, "seq": seq, "content": text}


def work_after(log, cursor):
    """模拟 PostgreSQL 按游标返回 Work 事件；返回严格大于 cursor 的记录。"""
    return [item for item in log if item["seq"] > cursor]


def main():
    """四课场景：字节分帧、乱序去重、降级查询、Work 游标；无网络与睡眠。"""
    parser = Parser()
    raw = ("data: " + json.dumps(event("a", 5, "你"), ensure_ascii=False) + "\n\n").encode()
    frames = []
    for byte in raw:
        frames.extend(parser.push(bytes([byte])))
    assert len(frames) == 1 and frames[0]["content"] == "你"
    print("01 通过：中文 UTF-8 每字节分块仍正确拼成完整帧。")
    feed = Feed()
    feed.accept(frames[0])
    feed.accept(event("c", 7, "！"))
    feed.accept(event("b", 6, "好"))
    feed.accept(event("b", 6, "好"))
    assert feed.text == "你好！"
    feed.accept({"id": "t", "type": "terminal", "content": "完整答案"})
    assert feed.text == "完整答案"
    print("02 通过：基线不必从 1 开始；乱序缓冲、去重及终态替换正确。")
    gap = Feed()
    gap.accept(event("a", 1, "旧"))
    gap.accept(event("z", 30, "不能拼接"))
    assert gap.degraded
    gap.recover({"content": "查询所得", "status": "succeeded"})
    gap.accept(event("late", 2, "迟到"))
    assert gap.text == "查询所得"
    changed = Feed()
    changed.accept(event("a", 1, "旧"))
    changed.accept(event("b", 2, "新", stream="s2"))
    assert changed.degraded
    print("03 通过：超窗缺口或 stream 更换会降级；恢复靠查询而非继续拼接。")
    log = [{"seq": 1}, {"seq": 2}, {"seq": 3}]
    assert work_after(log, 1) == [{"seq": 2}, {"seq": 3}]
    assert work_after(log, 3) == []
    print("04 通过：Work 游标续读来自持久事件集合，与 Chat 增量重放不同。")


if __name__ == "__main__":
    main()
