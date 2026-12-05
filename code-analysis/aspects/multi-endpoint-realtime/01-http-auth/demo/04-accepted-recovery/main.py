"""模拟响应丢失后的原意图恢复；内存只替代持久状态，不模拟数据库并发。"""
from copy import deepcopy


class Commands:
    """单账户、单对话、串行命令模型；用回执区分已接收与正在执行。"""

    def __init__(self):
        """创建空回执和 Run 集合；无输入返回，仅初始化当前实例。"""
        self.receipts = {}
        self.runs = {}

    def send(self, key, content):
        """返回状态、响应及重放标记；成功时创建 queued Run 和回执。

        相同键内容变化返回冲突；其他新键在已有 active Run 时返回忙碌。
        输入假定已通过身份与请求校验，函数不抛出预期业务异常。
        """
        if key in self.receipts:
            previous_content, response = self.receipts[key]
            if previous_content != content:
                return 409, {"code": "idempotency_conflict"}, False
            # 返回副本，避免客户端修改对象意外改写服务端教学存储。
            return 202, deepcopy(response), True
        if any(run["status"] == "queued" for run in self.runs.values()):
            return 409, {"code": "conversation_busy"}, False
        run_id = f"run-{len(self.runs) + 1}"
        run = {"run_id": run_id, "status": "queued"}
        self.runs[run_id] = run
        self.receipts[key] = (content, {"run": deepcopy(run)})
        return 202, {"run": deepcopy(run)}, False

    def query(self, run_id):
        """查询模拟权威 Run 快照，不修改状态；不存在的 ID 会抛 KeyError。"""
        return deepcopy(self.runs[run_id])


def main():
    """注入提交后响应丢失，再查询及原键重放；断言验证无重复 Run。"""
    service = Commands()
    intent = ("教学意图键-A", "请解释 HTTP")
    try:
        service.send(*intent)
        # 丢失发生在服务端写入之后。客户端只知道超时，不知道是否已提交。
        raise TimeoutError("模拟响应在返回途中丢失")
    except TimeoutError:
        print("客户端：响应未知，保留原键与内容。")
    # 假设对话查询已发现这个 Run。生产端应按账户/对话查询与对账，不能猜 ID。
    snapshot = service.query("run-1")
    assert snapshot["status"] == "queued"
    status, body, replayed = service.send(*intent)
    assert status == 202 and replayed and body["run"]["run_id"] == "run-1"
    assert len(service.runs) == 1
    assert service.send(intent[0], "换了内容")[1]["code"] == "idempotency_conflict"
    assert service.send("教学意图键-B", "另一条消息")[1]["code"] == "conversation_busy"
    # 不调用模型；只模拟执行者后来提交了终态。旧回执仍是接收时的快照。
    service.runs["run-1"]["status"] = "succeeded"
    assert service.send(*intent)[1]["run"]["status"] == "queued"
    assert service.query("run-1")["status"] == "succeeded"
    print("通过：原键恢复只产生 1 个 Run；两种 409 可区分。")
    print("通过：接收回执是 queued，最新查询是 succeeded；202 不代表完成。")


if __name__ == "__main__":
    main()
