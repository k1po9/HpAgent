"""逐片投递、租约令牌和未知结果的内存模型；不向任何渠道发送消息。"""


class Outbox:
    """单条启动事件的领取模型；区别于可能已对外发出的 Delivery。"""

    def __init__(self):
        """创建 pending 启动意图；worker 名称应唯一标识领取者。"""
        self.state, self.owner = "pending", None

    def claim(self, worker):
        """仅领取 pending；返回是否领取，成功改为 processing 并保存所有者。"""
        if self.state != "pending":
            return False
        self.state, self.owner = "processing", worker
        return True

    def recover_expired(self):
        """模拟确认租约已过期后的 start 事件恢复；不表示任意外部发送都可重试。"""
        if self.state == "processing":
            self.state, self.owner = "pending", None

    def finish(self, worker):
        """只有当前所有者可标 processed；旧所有者返回 False。"""
        if self.state != "processing" or self.owner != worker:
            return False
        self.state, self.owner = "processed", None
        return True


class Delivery:
    """一个教学投递记录；保存各片真实回执的替身，进度只在匹配租约下推进。"""

    def __init__(self, parts=2):
        """初始化待发送记录；parts 为分片总数，正整数，否则抛 ValueError。"""
        if parts < 1:
            raise ValueError("分片总数必须为正")
        self.total, self.part, self.epoch = parts, 0, 0
        self.state, self.receipts, self.decisions = "pending", [], []

    def claim(self, authorized=True):
        """领取待发送片，返回新令牌；无权则取消，不可领取返回 None。"""
        if self.state != "pending":
            return None
        if not authorized:
            self.state = "cancelled"
            return None
        self.epoch += 1
        self.state = "sending"
        return self.epoch

    def finish(self, token, outcome, message_id=None):
        """匹配当前发送者才写回结果；返回是否更新，不匹配不推进任何状态。

        accepted 必须带模拟 provider ID；未知 outcome 抛 ValueError。
        """
        if self.state != "sending" or token != self.epoch:
            return False
        if outcome not in {"accepted", "failed", "uncertain"}:
            raise ValueError("未知结果")
        if outcome == "accepted":
            if message_id is None:
                raise ValueError("接受回执必须提供消息 ID")
            self.part += 1
            self.receipts.append({"part": self.part, "message_id": message_id})
            self.state = "accepted" if self.part == self.total else "pending"
        else:
            self.state = outcome
        return True

    def sender_lost(self):
        """模拟 sending 租约过期；结果变 uncertain，不自动返回 pending。"""
        if self.state == "sending":
            self.state = "uncertain"

    def decide_retry(self):
        """显式接受重复风险后允许重试当前片；保留之前回执，非法状态抛 ValueError。

        这只是聊天投递模型；生产 Work 决议还必须经过带版本的 Work 命令。
        """
        if self.state not in {"failed", "uncertain"}:
            raise ValueError("当前状态不需要重试决议")
        self.decisions.append("retry_accepting_duplicate_risk")
        self.state = "pending"


def main():
    """验证四组投递边界；输出教学状态，无外部通信。"""
    event = Outbox()
    assert event.claim("worker-A") and not event.claim("worker-B")
    event.recover_expired()
    assert event.claim("worker-B")
    assert not event.finish("worker-A") and event.finish("worker-B")
    revoked = Delivery()
    assert revoked.claim(authorized=False) is None and revoked.state == "cancelled"
    print("01 通过：Outbox 可按租约恢复且拒绝旧所有者；通知存在不代替发送授权。")
    d = Delivery()
    first = d.claim()
    assert d.finish(first, "accepted", "qq-1")
    assert d.part == 1 and d.state == "pending"
    second = d.claim()
    assert not d.finish(first, "accepted", "late")
    assert d.finish(second, "accepted", "qq-2") and d.state == "accepted"
    assert [x["message_id"] for x in d.receipts] == ["qq-1", "qq-2"]
    print("02 通过：逐片回执与旧令牌隔离，不靠总布尔值推断完成。")
    d = Delivery(1)
    old = d.claim()
    d.sender_lost()
    assert d.state == "uncertain" and d.claim() is None
    assert not d.finish(old, "accepted", "迟到回执")
    print("03 通过：发送者失联保留 uncertain，不能自动重领。")
    d.decide_retry()
    current = d.claim()
    assert not d.finish(old, "accepted", "旧发送者")
    assert d.finish(current, "accepted", "qq-new")
    assert d.decisions == ["retry_accepting_duplicate_risk"]
    print("04 通过：显式决议恢复，并保留重复风险；accepted 不等于已读。")


if __name__ == "__main__":
    main()
