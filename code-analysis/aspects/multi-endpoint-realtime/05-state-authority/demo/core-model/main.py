"""演示权威状态、TTL 缓存、实时通知与投递状态的独立性。"""
from copy import deepcopy


class Model:
    """单进程状态模型；普通字典只作为 PG/Redis 的教学替身，不保证持久性。"""

    def __init__(self):
        """建立执行中状态和空订阅；不连接 Redis，不触发真实投递。"""
        self.authority = {"status": "running", "content": ""}
        self.cache = {}
        self.callbacks = []
        self.delivery = "pending"
        self.frozen_context = None
        self.event_seq = 0
        self.degraded = False

    def cache_put(self, key, value, now, ttl):
        """写入缓存副本及失效时间；参数为合成数据，修改缓存但不修改权威状态。"""
        self.cache[key] = (deepcopy(value), now + ttl)

    def cache_get(self, key, now):
        """读取未过期缓存的副本；不存在或到期返回 None，无持久状态变更。"""
        item = self.cache.get(key)
        return deepcopy(item[0]) if item and now < item[1] else None

    def freeze(self, key, now):
        """模拟选中群聊上下文后冻结到执行输入；缓存失效使用空列表。"""
        self.frozen_context = self.cache_get(key, now) or []

    def publish(self, event, fail=False):
        """向当前订阅者发副本；失败标降级并返回 False，无订阅者也不会保存离线事件。"""
        if fail or self.degraded:
            self.degraded = True
            return False
        for callback in self.callbacks:
            callback(deepcopy(event))
        return True

    def progress(self, text, throttled=False):
        """限频先于分配序号；被限频返回 None，否则发送本生命周期内的下一号。"""
        if throttled:
            return None
        self.event_seq += 1
        self.publish({"seq": self.event_seq, "text": text})
        return self.event_seq

    def commit(self, content):
        """模拟持久终态提交；不依赖 Redis 成功，也不改变渠道投递状态。"""
        self.authority = {"status": "succeeded", "content": content}


def main():
    """四组断言观察各状态的独立变化；仅输出场景结论。"""
    m = Model()
    m.cache_put("group", ["消息甲"], 0, 5)
    m.freeze("group", 1)
    assert m.cache_get("group", 5) is None and m.frozen_context == ["消息甲"]
    print("01 通过：缓存过期不撤销已冻结输入。")
    assert m.progress("被抑制进度", throttled=True) is None
    assert m.progress("执行中") == 1
    received = []
    m.callbacks.append(received.append)
    assert received == []
    m.progress("下一步")
    assert received[0]["seq"] == 2
    print("02 通过：先限频后编号；晚订阅收不到过去通知。")
    assert not m.publish({"delta": "临时片段"}, fail=True)
    m.commit("完整答复")
    assert m.authority["status"] == "succeeded" and m.degraded
    print("03 通过：实时通知失败不阻止权威终态提交。")
    visible = {"content": "临时片段"}
    visible = deepcopy(m.authority)
    assert visible["content"] == "完整答复" and m.delivery == "pending"
    print("04 通过：权威查询替换临时显示；Run 成功不意味着已投递。")


if __name__ == "__main__":
    main()
