"""用内存记录演示会话摘要、过期与撤销；不打印令牌，不连接浏览器或数据库。"""
import hashlib
import hmac
import secrets


class Sessions:
    """单进程会话教学存储；每个实例拥有独立随机摘要密钥，不承担生产安全保证。"""

    def __init__(self):
        """初始化空记录和临时密钥；无输入、无返回值，只改变当前实例。"""
        self.pepper = secrets.token_bytes(32)
        self.rows = {}

    def digest(self, token):
        """将字符串令牌转为 HMAC 摘要字节；不修改记录，不返回原文。"""
        return hmac.new(self.pepper, token.encode(), hashlib.sha256).digest()

    def login(self, account, now):
        """为已验证的模拟账户签发令牌；输入逻辑时间，返回令牌并新增一条记录。

        本例不执行密码验证；调用者应把 account 看作凭据校验之后得到的身份。
        """
        token = secrets.token_urlsafe(32)
        self.rows[self.digest(token)] = {
            "account": account, "expires": now + 100, "idle": now + 30,
            "revoked": False, "active": True,
        }
        return token

    def authenticate(self, token, now):
        """按令牌和逻辑时间查账户；失效返回 None，成功滑动闲置期限。

        绝对期限不延长；输入 None 代表没有 Cookie。无预期异常。
        """
        if not token:
            return None
        row = self.rows.get(self.digest(token))
        if row is None or row["revoked"] or not row["active"]:
            return None
        if now >= row["expires"] or now >= row["idle"]:
            return None
        # 活跃请求只延长闲置期限，而且不能跨过绝对到期时间。
        row["idle"] = min(row["expires"], now + 30)
        return row["account"]

    def revoke(self, token):
        """撤销已知令牌；修改对应记录，无返回值；未知令牌不做任何更改。"""
        row = self.rows.get(self.digest(token))
        if row is not None:
            row["revoked"] = True


def main():
    """用逻辑时钟验证六类边界；断言失败中止，无等待、无真实凭据。"""
    store = Sessions()
    token = store.login("教学账户", 0)
    assert store.authenticate(None, 1) is None
    assert store.authenticate("虚构且不存在的令牌", 1) is None
    assert store.authenticate(token, 20) == "教学账户"
    assert store.rows[store.digest(token)]["idle"] == 50
    assert store.authenticate(token, 50) is None
    print("通过：缺 Cookie、未知令牌、滑动期限、闲置到期。")
    token = store.login("教学账户", 0)
    for now in (20, 40, 60, 80, 99):
        assert store.authenticate(token, now) == "教学账户"
    assert store.authenticate(token, 100) is None
    token = store.login("教学账户", 0)
    store.revoke(token)
    assert store.authenticate(token, 1) is None
    print("通过：持续活跃不能越过绝对期限；撤销立即生效。")


if __name__ == "__main__":
    main()
