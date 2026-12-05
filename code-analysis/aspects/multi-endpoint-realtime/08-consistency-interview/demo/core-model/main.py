"""组合本教材 04/06/07 Demo 演练故障；只加载课程代码，不执行生产模块。"""
import runpy
from pathlib import Path


def load_model(module, name):
    """从同一课程树加载指定模型类；缺文件/符号抛异常，不下载任何依赖。

    run_path 的默认名称不是 __main__，因此不会运行被加载脚本的 main 场景。
    """
    course = Path(__file__).resolve().parents[3]
    path = course / module / "demo" / "core-model" / "main.py"
    return runpy.run_path(str(path))[name]


class View:
    """模拟账户和对象切换的前端代次；这里只保护显示，不替代服务端授权。"""

    def __init__(self):
        """建立账户 A 对象 1 的展示边界，尚无内容。"""
        self.account, self.object_id, self.generation, self.content = "A", 1, 0, ""

    def ticket(self):
        """冻结请求归属三元组；返回不可变元组，不改变视图。"""
        return self.account, self.object_id, self.generation

    def switch(self, account, object_id):
        """切换账户或对象并增加代次、清空内容；实际网络取消在本例省略。"""
        self.account, self.object_id = account, object_id
        self.generation += 1
        self.content = ""

    def apply(self, ticket, content):
        """只应用仍属于当前边界的响应；返回是否接受，拒绝时不修改视图。"""
        if ticket != self.ticket():
            return False
        self.content = content
        return True


def main():
    """跨四课推演已提交、迟到响应、增量降级和未知投递；断言失败立即退出。"""
    Engine = load_model("04-run-admission", "Engine")
    Feed = load_model("06-sse-sync", "Feed")
    Delivery = load_model("07-outbox-delivery", "Delivery")
    engine = Engine()
    try:
        # 同一执行入口代表渠道适配后的共享命令；没有伪造真实 HTTP/QQ 连接。
        rid = engine.send("channel-intent", "问题")
        assert engine.send("channel-intent", "问题") == rid
        print("01 通过：入口重复不创建第二个 Run。")
        view = View()
        old = view.ticket()
        view.switch("B", 1)
        assert not view.apply(old, "旧账户结果") and view.content == ""
        assert view.apply(view.ticket(), "新账户结果")
        print("02 通过：对象 ID 相同也不能跨账户/代次应用旧响应。")
        feed = Feed()
        feed.accept({"id": "e1", "type": "delta", "stream": "s1", "seq": 1, "content": "临时"})
        feed.accept({"id": "e9", "type": "delta", "stream": "s2", "seq": 2, "content": "错误拼接"})
        engine.finish(rid, "权威结果")
        feed.recover({**engine.snapshot(rid), "content": "权威结果"})
        assert feed.degraded and feed.text == "权威结果"
        print("03 通过：断流后依权威事实收敛，不把新流增量拼进旧流。")
        delivery = Delivery(1)
        delivery.claim()
        delivery.sender_lost()
        assert engine.snapshot(rid)["status"] == "succeeded" and delivery.state == "uncertain"
        assert len(engine.remote) == 0  # 本演练没有真正启动任何外部执行器。
        assert engine.db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
        print("04 通过：投递未知独立于 Run 成功，不重跑内容任务修复投递。")
    finally:
        engine.db.close()


if __name__ == "__main__":
    main()
