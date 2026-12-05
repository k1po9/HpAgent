"""离线演示 HTTP 请求字段和 JSON 校验；不打开端口，不调用真实 API。"""
import json


def receive(method, path, headers, raw_body):
    """接收模拟请求并返回状态码、JSON 字节；不保存状态，不抛出预期输入错误。

    method/path 是字符串，headers 的键须已小写化，raw_body 是 UTF-8 字节。
    身份、附件、框架依赖注入都不在本例内；只有通过校验才返回接收状态。
    """
    def respond(status, code):
        """把状态说明编码为 JSON 字节；参数均由本函数控制，无外部副作用。"""
        return status, json.dumps({"code": code}, ensure_ascii=False).encode("utf-8")

    if path != "/api/v1/conversations/demo/messages":
        return respond(404, "resource_not_found")
    if method != "POST":
        return respond(405, "method_not_allowed")
    media = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media != "application/json":
        return respond(415, "unsupported_media_type")
    try:
        # 字节先解码成文字，再解析成对象：这两步都可能失败。
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return respond(400, "malformed_request")
    # 本例只教学 content 字段；生产模型还允许策略和附件字段。
    if not isinstance(payload, dict) or set(payload) != {"content"}:
        return respond(422, "validation_error")
    if not isinstance(payload["content"], str):
        return respond(422, "validation_error")
    content = payload["content"].replace("\r\n", "\n").replace("\r", "\n")
    if not content.strip():
        return respond(422, "empty_message")
    if len(content) > 32000 or len(content.encode("utf-8")) > 128 * 1024:
        return respond(413, "message_too_large")
    return respond(202, "accepted")


def main():
    """运行八个固定场景；断言失败会中止程序，成功只打印状态码，不写文件。"""
    path = "/api/v1/conversations/demo/messages"
    headers = {"content-type": "application/json; charset=utf-8"}
    valid = json.dumps({"content": "你好\r\n世界"}, ensure_ascii=False).encode("utf-8")
    cases = [
        ("有效中文", "POST", headers, valid, 202),
        ("破损 JSON", "POST", headers, b'{"content":', 400),
        ("错误字段类型", "POST", headers, b'{"content":5}', 422),
        ("伪造账户字段", "POST", headers, b'{"content":"hi","account_id":"x"}', 422),
        ("空消息", "POST", headers, b'{"content":" "}', 422),
        ("错误媒体类型", "POST", {}, valid, 415),
        ("错误方法", "PUT", headers, valid, 405),
        ("过长消息", "POST", headers, json.dumps({"content": "x" * 32001}).encode(), 413),
    ]
    for label, method, request_headers, body, expected in cases:
        status, response = receive(method, path, request_headers, body)
        assert status == expected, label
        assert isinstance(json.loads(response), dict), label
        print(f"{label}：{status}")
    print("通过：8 个请求场景；202 只表示模拟接收。")


# 被作为脚本执行才运行场景；被导入时仅提供函数。
if __name__ == "__main__":
    main()
