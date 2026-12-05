"""用内存事务演示消息/Run/Outbox 原子接收；不运行 Temporal 或模型。"""
import sqlite3


class Engine:
    """单对话教学引擎；SQLite 替代 PG，集合替代可按稳定 ID 查询的远程执行器。"""

    def __init__(self):
        """初始化内存表与远程模拟器；无外部 I/O，无返回值。"""
        self.db = sqlite3.connect(":memory:")
        self.db.executescript("""
        CREATE TABLE runs(id INTEGER PRIMARY KEY, status TEXT);
        CREATE UNIQUE INDEX one_active ON runs((1)) WHERE status IN ('queued','running','cancelling');
        CREATE TABLE messages(run_id INTEGER, role TEXT, content TEXT, status TEXT);
        CREATE TABLE receipts(key TEXT PRIMARY KEY, payload TEXT, run_id INTEGER);
        CREATE TABLE outbox(run_id INTEGER PRIMARY KEY, state TEXT);
        """)
        self.remote = set()

    def send(self, key, payload, fail=False):
        """原子接收意图，返回 Run ID；同键异内容/忙碌抛 ValueError，故障抛 RuntimeError。

        with db 在正常退出时提交，异常退出时回滚；外部执行不在事务中进行。
        """
        with self.db:
            old = self.db.execute("SELECT payload,run_id FROM receipts WHERE key=?", (key,)).fetchone()
            if old:
                if old[0] != payload:
                    raise ValueError("idempotency_conflict")
                return old[1]
            if self.db.execute("SELECT 1 FROM runs WHERE status IN ('queued','running','cancelling')").fetchone():
                raise ValueError("conversation_busy")
            run_id = self.db.execute("INSERT INTO runs(status) VALUES ('queued')").lastrowid
            self.db.executemany("INSERT INTO messages VALUES (?,?,?,?)", [
                (run_id, "user", payload, "accepted"), (run_id, "assistant", "", "pending")])
            if fail:
                raise RuntimeError("模拟事务中途失败")
            self.db.execute("INSERT INTO outbox VALUES (?,'pending')", (run_id,))
            self.db.execute("INSERT INTO receipts VALUES (?,?,?)", (key, payload, run_id))
        return run_id

    def dispatch(self, run_id, lose_response=False):
        """提交领取后启动模拟远程执行；响应丢失抛 TimeoutError，留下 processing 事实。"""
        with self.db:
            changed = self.db.execute("UPDATE outbox SET state='processing' WHERE run_id=? AND state='pending'",
                                      (run_id,)).rowcount
        if not changed:
            return False
        # 模拟服务按稳定 Workflow ID 拒绝重复创建；重复调用仍对应同一执行。
        self.remote.add(f"workflow-{run_id}")
        if lose_response:
            raise TimeoutError("远程已启动但响应未知")
        with self.db:
            self.db.execute("UPDATE outbox SET state='processed' WHERE run_id=?", (run_id,))
        return True

    def recover_start(self, run_id):
        """模拟已确认启动事件租约过期后的重领；只适用于本例 start 事件，无返回值。"""
        with self.db:
            self.db.execute("UPDATE outbox SET state='pending' WHERE run_id=? AND state='processing'", (run_id,))

    def finish(self, run_id, content):
        """原子写入 Run 与助手终态；只模拟成功，不实现 Execution fence 或 Work 规则。"""
        with self.db:
            self.db.execute("UPDATE runs SET status='succeeded' WHERE id=?", (run_id,))
            self.db.execute("UPDATE messages SET status='completed',content=? WHERE run_id=? AND role='assistant'",
                            (content, run_id))

    def snapshot(self, run_id):
        """读取已提交 Run 状态；未知 ID 抛 LookupError，不修改状态。"""
        row = self.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise LookupError("Run 不存在")
        return {"run_id": run_id, "status": row[0]}


def main():
    """依次验证原子回滚、幂等准入、远程恢复和消息终态，最后释放内存连接。"""
    engine = Engine()
    try:
        try:
            engine.send("A", "问题", fail=True)
        except RuntimeError:
            pass
        assert engine.db.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
        assert engine.db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        print("01 通过：中途异常同时回滚消息和 Run。")
        rid = engine.send("A", "问题")
        assert engine.send("A", "问题") == rid
        for key, payload, reason in [("A", "改变", "idempotency_conflict"), ("B", "新问题", "conversation_busy")]:
            try:
                engine.send(key, payload)
            except ValueError as exc:
                assert str(exc) == reason
            else:
                raise AssertionError("应该拒绝")
        print("02 通过：同键重放优先于新意图准入。")
        try:
            engine.dispatch(rid, lose_response=True)
        except TimeoutError:
            pass
        engine.recover_start(rid)
        assert engine.dispatch(rid) and len(engine.remote) == 1
        print("03 通过：稳定执行 ID 恢复未知启动，不重复创建远程执行。")
        engine.finish(rid, "答复")
        assert engine.snapshot(rid)["status"] == "succeeded"
        assert engine.db.execute("SELECT status FROM messages WHERE role='assistant'").fetchone()[0] == "completed"
        print("04 通过：业务终态和消息投影一致；未模拟 Work 完成或 QQ 已读。")
    finally:
        engine.db.close()


if __name__ == "__main__":
    main()
