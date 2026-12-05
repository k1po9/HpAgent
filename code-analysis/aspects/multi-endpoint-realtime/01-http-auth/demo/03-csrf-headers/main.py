"""演示已认证写请求的 Origin、CSRF 和幂等键格式校验；不发送 HTTP。"""
import hmac
from urllib.parse import urlsplit
from uuid import UUID


def guard(authenticated, headers, key_values):
    """返回模拟 HTTP 状态和稳定错误码；无状态修改，无预期输入异常。

    headers 的键须小写化，key_values 保留重复头以检测重复幂等键。
    固定字符串只是教学 CSRF 标记，不是任何真实环境的秘密。
    """
    if not authenticated:
        return 401, "unauthenticated"
    origin = headers.get("origin")
    if not origin:
        # 生产 request_origin 也会从 Referer 提取 scheme 与 netloc。
        referer = urlsplit(headers.get("referer", ""))
        origin = f"{referer.scheme}://{referer.netloc}" if referer.netloc else ""
    if origin != "https://lesson.invalid" or not hmac.compare_digest(
        headers.get("x-csrf-token", ""), "lesson-csrf-marker"
    ):
        return 403, "csrf_invalid"
    if len(key_values) != 1:
        return 422, "validation_error"
    value = key_values[0]
    try:
        parsed = UUID(value)
    except ValueError:
        return 422, "validation_error"
    if str(parsed) != value.lower():
        return 422, "validation_error"
    return 200, "guard_passed"


def main():
    """检查六类拒绝与一个成功；通过守卫不代表已创建 Run。"""
    key = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    good = {"origin": "https://lesson.invalid", "x-csrf-token": "lesson-csrf-marker"}
    cases = [
        (False, good, [key], 401),
        (True, {**good, "origin": "https://other.invalid"}, [key], 403),
        (True, {"origin": good["origin"]}, [key], 403),
        (True, good, [], 422),
        (True, good, [key, key], 422),
        (True, good, [key.replace("-", "")], 422),
        (True, good, [key], 200),
    ]
    for authenticated, headers, keys, expected in cases:
        status, _ = guard(authenticated, headers, keys)
        assert status == expected
    fallback = {"referer": "https://lesson.invalid/page", "x-csrf-token": good["x-csrf-token"]}
    assert guard(True, fallback, [key.upper()])[0] == 200
    print("通过：7 个守卫场景及 Referer/大写 UUID 边界。")
    print("200 在此只表示守卫通过，生产发送命令通常返回 202。")


if __name__ == "__main__":
    main()
