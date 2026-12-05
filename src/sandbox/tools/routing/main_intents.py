"""Select the registered and root tools that match a Main request."""
import re
from collections.abc import Sequence

from .models import ResourceFact

_WORK = r"任务|委托|持续工作|(?<![a-z0-9])work(?![a-z0-9])"
_WORK_ACTIONS = (
    (r"创建|新建|新增|建立|接受|安排|\bcreate\b|\bnew\b", "accept_work"),
    (r"修改|变更|更新|调整|改成|\b(?:update|revise)\b", "revise_work"),
    (r"暂停|恢复|继续|停止|取消|终止|\b(?:pause|resume|stop|cancel)\b", "control_work"),
    (r"推进|立即执行|重试|补跑|\b(?:advance|retry)\b", "advance_work"),
    (r"关联|绑定|\blink\b", "link_work"),
)
_FILE_FORMATS = {
    "pdf": r"(?<![a-z0-9])pdf(?![a-z0-9])",
    "docx": r"(?<![a-z0-9])(?:word|docx)(?![a-z0-9])",
    "xlsx": r"(?<![a-z0-9])(?:excel|xlsx)(?![a-z0-9])|电子表格|工作簿",
    "pptx": r"(?<![a-z0-9])(?:pptx?|powerpoint)(?![a-z0-9])|幻灯片|演示文稿",
}
_FILE_READERS = {
    "pdf": ("inspect_pdf", "read_pdf_pages"),
    "docx": ("inspect_docx", "read_docx_paragraphs"),
    "xlsx": ("inspect_workbook", "read_sheet_range"),
    "pptx": ("inspect_presentation", "read_slide"),
}
_FILE_CREATORS = {"docx": "create_docx", "xlsx": "create_workbook", "pptx": "create_presentation"}


def _work_tools(text: str) -> list[str]:
    recurring = re.search(r"(?:每天|每周|每月|定期|持续).{0,20}(?:跟踪|监控|推送|提醒|收集|汇报|发给我|给我发)", text)
    if not re.search(_WORK, text):
        return ["accept_work"] if recurring else []
    tools = [tool for pattern, tool in _WORK_ACTIONS if re.search(pattern, text)]
    if recurring and "accept_work" not in tools:
        tools.append("accept_work")
    exact_id = re.search(r"(?<![0-9a-f])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![0-9a-f])", text)
    if re.search(r"查询|查看|列出|有哪些|进度|状态|详情|\b(?:list|show|status)\b", text):
        specific = re.search(r"这个|该任务|这项|编号|详情|进度|任务\s*(?:#|[0-9a-f]{8}-)", text)
        tools.append("get_work" if specific or exact_id else "list_works")
    if any(tool in {"revise_work", "control_work", "advance_work", "link_work"} for tool in tools):
        tools.insert(0, "get_work")
    if "get_work" in tools and not exact_id:
        tools.insert(0, "list_works")
    return tools


def _file_tools(text: str, resources: Sequence[ResourceFact]) -> list[str]:
    tools = []
    mentioned = {kind for kind, pattern in _FILE_FORMATS.items() if re.search(pattern, text)}
    present = {resource.extension for resource in resources if resource.extension}
    has_reference = bool(mentioned or re.search(
        r"文件|附件|上传|这份报告|上次的.*报告|文档|表格|工作区|\b(?:file|attachment|document)\b", text
    ))
    discover = (re.search(r"找文件|有哪些文件|浏览文件|列出.*文件|工作区.*文件|\blist files\b", text)
                or not present and re.search(r"上次的.*(?:文件|报告)", text))
    if discover:
        tools.append("list_run_candidates")
        if re.search(r"使用|用上次|选|打开|阅读|分析|总结|\buse\b", text):
            tools.append("select_run_candidate")

    convert = has_reference and re.search(r"转换|转成|转为|另存为|\bconvert\b", text) and "pdf" in mentioned
    if convert:
        tools.append("convert_file_to_pdf")
    if not convert and re.search(r"生成|创建|制作|做一份|做个|导出|起草|写一份|\b(?:create|generate|export)\b", text):
        tools.extend(tool for kind, tool in _FILE_CREATORS.items() if kind in mentioned)

    modify = re.search(r"修改|替换|编辑|更新|追加|写入|填入|改成|\b(?:edit|replace|append|update)\b", text)
    if modify and (has_reference or present):
        kinds = mentioned or present
        if "docx" in kinds:
            tools.append("append_docx_section" if re.search(r"追加|新增.*章节|append", text) else "replace_docx_text")
        if "xlsx" in kinds:
            tools.append("write_sheet_range")
        if "pptx" in kinds:
            tools.append("replace_slide")

    if has_reference and not present and (modify or convert):
        tools.extend(("list_run_candidates", "select_run_candidate"))
    read = re.search(r"阅读|读取|读一下|读这|看一下|看看|打开|总结|摘要|概括|分析|解析|检查|提取|查找|搜索|统计|\b(?:read|inspect|analyze|summarize|extract)\b", text)
    web_reference = re.search(r"https?://|网页|网站|搜索引擎", text)
    if read and (has_reference or present and not web_reference):
        kinds = mentioned & present or present
        if not present and has_reference:
            tools.extend(("list_run_candidates", "select_run_candidate"))
        elif kinds:
            specialized = [tool for kind, readers in _FILE_READERS.items() if kind in kinds for tool in readers]
            tools.extend(specialized or ("read_file",))
            if re.search(r"提取.*表格|extract.*table", text):
                tools.extend(f"extract_{kind}_tables" for kind in ("pdf", "docx") if kind in kinds)
            for pattern, tool in (
                (r"文件结构|编码|行数|结构信息", "inspect_file"),
                (r"查找|搜索|\bsearch\b", "search_file"),
                (r"次数|出现几次|count", "count_matches"),
                (r"字数|字符数|文本统计|word count", "text_stats"),
            ):
                if re.search(pattern, text):
                    tools.append(tool)
    return tools


def main_intent_tools(query: str, resources: Sequence[ResourceFact]) -> list[str]:
    text = query.casefold()
    tools = [*_work_tools(text), *_file_tools(text, resources)]
    if re.search(r"联网(?:搜索|查找|查|搜)|网页搜索|网上(?:查|搜)|上网|搜索(?:网页|网络)|搜索引擎|\b(?:web search|search online)\b", text):
        tools.append("web_search")
    if re.search(r"(?:读|打开|读取|抓取|总结|分析|访问|查看).{0,12}(?:网页|网站|链接)|\b(?:open|read|fetch) (?:this |the )?(?:page|url|website)", text) or (
        re.search(r"https?://", text) and re.search(r"读|查看|总结|分析|打开|内容|\b(?:read|summarize|open)\b", text)
    ) or ("web_search" in tools and re.search(r"核实|查证|原文|全文", text)):
        tools.append("web_fetch")
    if re.search(r"深度(?:调研|研究)|深入(?:调研|研究)|多来源|多源(?:信息|调查|调研)|研究报告|调研报告|\b(?:deep research|research report)\b", text):
        tools.append("capability__research__v1")
    if re.search(r"(?:生成|制作|创建|修改|编辑|构建|设计|做|\b(?:create|generate|edit)\b).{0,20}"
                 r"(?:(?<![a-z0-9])html(?![a-z0-9])|交互式(?:页面|网页|仪表盘))", text):
        tools.append("capability__html__v1")
    if re.search(r"采用.*(?:成果|结果|输出)|\badopt\b.*\bresult\b", text):
        tools.append("result__adopt")
    if re.search(r"(?:保存|归档|持久化).{0,16}(?:成果|结果|输出|工作区|报告)|(?:成果|结果|报告).{0,10}(?:保存|归档)|\bsave\b.*\bresult\b", text):
        tools.append("result__save")
    if re.search(r"验收|验证成果|登记证据|提交证据|\bacceptance evidence\b", text):
        tools.append("result__evidence")
    return list(dict.fromkeys(tools))
