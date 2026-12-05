"""用内存 SQLite 演示账户组合键、路由归属和消息序号；不读取产品数据库。"""
import sqlite3


def build_store():
    """返回独立内存连接并建立教学表；失败抛 SQLite 错误，不创建磁盘文件。"""
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
    CREATE TABLE identities(provider TEXT, subject TEXT, account TEXT, active INTEGER,
                            PRIMARY KEY(provider,subject));
    CREATE TABLE conversations(account TEXT, cid TEXT, last_seq INTEGER DEFAULT 0,
                               PRIMARY KEY(account,cid));
    CREATE TABLE bindings(account TEXT, route TEXT, cid TEXT,
                          PRIMARY KEY(account,route),
                          FOREIGN KEY(account,cid) REFERENCES conversations(account,cid));
    CREATE TABLE messages(account TEXT, cid TEXT, seq INTEGER, role TEXT,
                          status TEXT, content TEXT,
                          PRIMARY KEY(account,cid,seq),
                          FOREIGN KEY(account,cid) REFERENCES conversations(account,cid));
    """)
    return db


def resolve(db, provider, subject):
    """按渠道身份读取活跃账户，未知或撤销时返回 None；只读，不抛业务异常。"""
    row = db.execute("SELECT account FROM identities WHERE provider=? AND subject=? AND active=1",
                     (provider, subject)).fetchone()
    return row[0] if row else None


def bind(db, account, route, cid):
    """在调用方事务内保存同账户路由；外键不匹配时抛 IntegrityError。"""
    db.execute("INSERT INTO bindings VALUES (?,?,?)", (account, route, cid))


def append_pair(db, account, cid, content):
    """为一个对话分配连续两号并保存用户与助手占位；无归属抛 LookupError。

    本例由外层 with db 管理提交。SQLite 串行实验不证明 PostgreSQL 的并发锁行为。
    """
    row = db.execute("SELECT last_seq FROM conversations WHERE account=? AND cid=?",
                     (account, cid)).fetchone()
    if row is None:
        raise LookupError("对话不存在或不属于当前账户")
    first = row[0] + 1
    db.execute("UPDATE conversations SET last_seq=? WHERE account=? AND cid=?",
               (first + 1, account, cid))
    db.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?)", [
        (account, cid, first, "user", "accepted", content),
        (account, cid, first + 1, "assistant", "pending", ""),
    ])
    return first, first + 1


def main():
    """运行四课对应场景；断言失败中止，结束关闭内存连接。"""
    db = build_store()
    try:
        with db:
            db.executemany("INSERT INTO identities VALUES (?,?,?,1)",
                           [("web", "甲", "A"), ("qq", "101", "A"), ("qq", "202", "B")])
            db.executemany("INSERT INTO conversations(account,cid) VALUES (?,?)",
                           [("A", "cA"), ("B", "cB")])
        assert resolve(db, "web", "甲") == resolve(db, "qq", "101") == "A"
        print("01 通过：两个渠道身份可归属同一账户。")
        with db:
            bind(db, "A", "bot/群1", "cA")
            bind(db, "B", "bot/群1", "cB")
        assert db.execute("SELECT count(*) FROM bindings").fetchone()[0] == 2
        print("02 通过：同房间路由按账户分别绑定。")
        with db:
            assert append_pair(db, "A", "cA", "你好") == (1, 2)
            assert append_pair(db, "A", "cA", "再问一次") == (3, 4)
        assert db.execute("SELECT role,status FROM messages WHERE seq=2").fetchone() == ("assistant", "pending")
        print("03 通过：消息序号与助手占位由持久记录表达。")
        try:
            with db:
                bind(db, "B", "越权路由", "cA")
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("组合外键必须拒绝越权绑定")
        with db:
            db.execute("UPDATE identities SET active=0 WHERE provider='qq' AND subject='101'")
        assert resolve(db, "qq", "101") is None
        assert db.execute("SELECT * FROM conversations WHERE account='B' AND cid='cA'").fetchone() is None
        print("04 通过：账户过滤、组合外键与身份撤销分别生效。")
    finally:
        db.close()


if __name__ == "__main__":
    main()
