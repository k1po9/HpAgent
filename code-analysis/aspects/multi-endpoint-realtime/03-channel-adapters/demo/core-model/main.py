"""用合成 OneBot 事件演示路由、触发、去重键和连接代次；不连接 QQ。"""
import hashlib
import json
from collections import deque


def stable(value):
    """把 JSON 兼容对象规范序列化并求稳定摘要；返回十六进制字符串，不修改输入。"""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def normalize(raw):
    """将教学群消息转为路由、稳定键和文本；缺身份/外部 ID 时抛 ValueError。

    本例只接受群聊数组消息；图片只记录来源，不执行下载或视觉理解。
    """
    for field in ("self_id", "user_id", "group_id", "message_id"):
        if raw.get(field) in (None, ""):
            raise ValueError("协议字段缺失")
    route = {"channel_type": "onebot11", "bot_id": str(raw["self_id"]),
             "scope": "group", "room_id": str(raw["group_id"]), "thread_id": ""}
    text, images, triggered = [], [], False
    for segment in raw["message"]:
        kind, data = segment["type"], segment["data"]
        if kind == "text":
            text.append(data["text"])
        elif kind == "at":
            triggered |= str(data["qq"]) == route["bot_id"]
        elif kind == "image":
            url = data.get("url", "")
            if url.startswith(("https://", "http://")):
                images.append(url)
            text.append("[图片]")
    key = "qq:" + stable([route, str(raw["user_id"]), str(raw["message_id"])])
    return {"route": route, "key": key, "content": "".join(text).strip(),
            "triggered": triggered, "images": images}


class Transport:
    """模拟单活跃连接及有限队列；动作应答独立处理，不拥有业务准入权。"""

    def __init__(self):
        """初始化代次、待应答表和队列；不创建连接或后台任务。"""
        self.epoch, self.queue, self.pending = 1, deque(), {}

    def event(self, epoch, message):
        """尝试入队，返回是否接受；过期或队列满时拒绝，不假装可靠补发。"""
        if epoch != self.epoch or len(self.queue) >= 1:
            return False
        self.queue.append((epoch, message))
        return True

    def ack(self, epoch, echo):
        """匹配当前连接的动作应答；返回成功标志并清除待应答项，不消费消息队列。"""
        if epoch != self.epoch or (epoch, echo) not in self.pending:
            return False
        del self.pending[(epoch, echo)]
        return True

    def consume(self):
        """取出一个业务事件；旧连接事件丢弃，返回 None；空队列也返回 None。"""
        if not self.queue:
            return None
        epoch, message = self.queue.popleft()
        return message if epoch == self.epoch else None


def main():
    """运行四个场景，断言路由与连接隔离；合成 URL 不会被访问。"""
    raw = {"self_id": "bot", "user_id": "user", "group_id": "room", "message_id": "m1",
           "message": [{"type": "text", "data": {"text": "你好"}}]}
    plain = normalize(raw)
    assert not plain["triggered"]
    raw["message"].append({"type": "at", "data": {"qq": "bot"}})
    selected = normalize(raw)
    assert selected["triggered"] and selected["content"] == "你好"
    print("01 通过：规范化与群聊触发是不同步骤。")
    assert selected["key"] == normalize(raw)["key"]
    assert selected["key"] != normalize({**raw, "self_id": "other-bot"})["key"]
    try:
        normalize({**raw, "message_id": None})
    except ValueError:
        pass
    else:
        raise AssertionError("不能用随机 UUID 掩盖外部消息 ID 缺失")
    print("02 通过：稳定路由与外部 ID 决定去重键。")
    t = Transport()
    assert t.event(1, selected)
    assert not t.event(1, selected)
    t.pending[(1, "e1")] = True
    assert t.ack(1, "e1") and len(t.queue) == 1
    t.epoch = 2
    assert t.consume() is None and not t.ack(1, "e1")
    print("03 通过：背压不阻塞应答，旧代次事件不能进入新连接。")
    raw["message"].append({"type": "image", "data": {"url": "https://image.invalid/a.png"}})
    result = normalize(raw)
    assert result["images"] and result["content"].endswith("[图片]")
    print("04 通过：图片来源与占位文字不等于视觉理解；统一命令由外层调用。")


if __name__ == "__main__":
    main()
