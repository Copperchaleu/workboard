"""On-demand Tianyan AI lookups through the locally authorized official CLI."""

import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter
from pydantic import Field

from .registry import Form
from .store import StoreError

COMMANDS = {"search": "companies", "registration": "registration-info",
            "shareholders": "shareholder-info", "changes": "change-records"}
REGISTRATION_FIELDS = {
    "name": ("name", "companyName"),
    "credit_code": ("creditCode", "unifiedSocialCreditCode"),
    "status": ("regStatus", "registrationStatus"),
    "organization_type": ("companyOrgType", "companyType"),
    "registered_capital": ("regCapital", "registeredCapital"),
    "currency": ("regCapitalCurrency", "registeredCapitalCurrency"),
    "founded_on": ("estiblishTime", "establishTime"),
    "approved_on": ("approvedTime",),
    "term_start": ("fromTime",),
    "term_end": ("toTime",),
    "authority": ("regInstitute", "registrationAuthority"),
    "address": ("regLocation", "registrationAddress"),
    "business_scope": ("businessScope",),
}
TABLE_FIELDS = {
    "shareholders": {
        "股东": ("name", "shareholderName", "investorName", "investmentName"),
        "类型": ("type", "entityType", "investorType", "shareholderType"),
        "持股比例": ("percent", "ratio", "shareholdingRatio", "capitalPercent", "holdRatio"),
        "认缴出资": ("subscribedCapital", "subscribedAmount", "capital", "amount", "subscribeAmount"),
        "实缴出资": ("paidCapital", "paidInCapital", "paidAmount", "actualCapital"),
    },
    "changes": {
        "变更日期": ("changeTime", "changeDate", "date"),
        "变更事项": ("changeItem", "item", "changeType", "type"),
        "变更前": ("contentBefore", "beforeContent", "before"),
        "变更后": ("contentAfter", "afterContent", "after"),
    },
}
SOURCE_NAMES = {"base": "工商登记", "shareholders": "工商登记股东", "shareholder": "工商登记股东",
                "enterprise": "企业公示", "annual": "年报股东", "changes": "工商变更"}


class TianyanQuery(Form):
    mode: Literal["search", "registration", "shareholders", "changes"]
    query: str = Field(min_length=1, max_length=200)
    page: int = Field(default=1, ge=1, le=100)


def _command():
    exe = shutil.which("tyc")
    if exe is None:
        return None
    path = Path(exe)
    if os.name != "nt" or path.suffix.lower() == ".exe":
        return [exe]
    # npm's .cmd shims must not interpret a company name as Windows shell syntax.
    package = path.parent / "node_modules" / "tyc-cli"
    try:
        info = json.loads((package / "package.json").read_text(encoding="utf-8"))
        bin_entry = info["bin"]
        if isinstance(bin_entry, dict):
            bin_entry = bin_entry["tyc"]
        script = (package / bin_entry).resolve()
    except (OSError, ValueError, KeyError, TypeError):
        return None
    node = shutil.which("node")
    if node and script.is_relative_to(package.resolve()) and script.is_file():
        return [node, str(script)]
    return None


def _run(*args, timeout=35):
    command = _command()
    if command is None:
        raise StoreError("未找到天眼 AI CLI，请安装官方 tyc CLI 后重新打开工作台。", 503)
    try:
        return subprocess.run([*command, *args], capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise StoreError("天眼 AI 请求等待超时，请稍后再试。", 504) from error
    except OSError as error:
        raise StoreError("本机无法启动天眼 AI CLI，请检查安装。", 503) from error


def _check(result):
    if result.returncode == 0:
        return
    error = (result.stderr + result.stdout).casefold()
    if "quota_exceeded" in error or "额度" in error or "http 429" in error:
        raise StoreError("天眼 AI 调用额度已用完或触发频率限制，请在天眼 AI 查看额度。", 429)
    if "http 403" in error or "permission_denied" in error or "forbidden" in error:
        raise StoreError("天眼 AI 拒绝了这项查询，请核对当前账号的数据权限。", 403)
    if any(word in error for word in ("授权尚未完成", "authorization_pending", "slow_down")):
        raise StoreError("请先在天眼查网页输入验证码并确认授权。", 409)
    if any(word in error for word in ("已过期", "expired_token", "invalid_grant", "未找到待恢复")):
        raise StoreError("天眼 AI 授权已过期，请重新发起授权。", 401)
    if any(word in error for word in ("未登录", "缺少", "unauthorized", "http 401", "authorization", "未配置")):
        raise StoreError("请先完成天眼 AI 授权。", 401)
    raise StoreError("天眼 AI 查询失败，请检查网络和账号权限。", 502)


def _value(item, keys):
    for key in keys:
        value = item.get(key)
        if type(value) in (str, int, float) and str(value).strip() not in ("", "-", "--"):
            return str(value).strip()
    return ""


def _date_value(value):
    try:
        return dt.date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return ""


def _registration(raw):
    sources = raw.get("sources")
    base = sources.get("base") if isinstance(sources, dict) else raw.get("data", raw)
    if not isinstance(base, dict) or base.get("empty"):
        return {}
    result = {}
    for field, keys in REGISTRATION_FIELDS.items():
        value = _value(base, keys)
        if field in ("founded_on", "approved_on", "term_start", "term_end"):
            value = _date_value(value)
        if value:
            result[field] = value
    names = base.get("historyNameList")
    if isinstance(names, list):
        result["aliases"] = [x for x in names if isinstance(x, str) and x.strip()][:50]
    legal_person = _value(base, ("legalPersonName", "legalRepresentative"))
    if legal_person:
        result["legal_person"] = legal_person
    return result


def _items(group):
    if isinstance(group, list):
        return [row for row in group if isinstance(row, dict)]
    if isinstance(group, dict):
        for key in ("items", "list", "rows", "records", "data", "result"):
            if isinstance(group.get(key), list):
                return _items(group[key])
            if isinstance(group.get(key), dict):
                nested = _items(group[key])
                if nested:
                    return nested
    return []


def _search(raw):
    return [{
        "name": name, "credit_code": _value(row, ("creditCode", "unifiedSocialCreditCode")),
        "status": _value(row, ("regStatus", "status")), "legal_person": _value(row, ("legalPersonName", "legalRepresentative")),
        "external_id": _value(row, ("id", "companyId")),
    } for row in _items(raw)[:5] if (name := _value(row, ("name", "companyName")))]


def _tables(raw, mode, page):
    sources = raw.get("sources")
    groups = sources if isinstance(sources, dict) else {mode: raw}
    tables = []
    has_more = False
    for key, group in groups.items():
        rows = _items(group)
        if not rows:
            continue
        fields = TABLE_FIELDS[mode]
        cells = [{label: value[:10000] for label, keys in fields.items() if (value := _value(row, keys))}
                 for row in rows[:10]]
        if not any(cells):
            # Preserve provider columns when that source returns a different table schema.
            cells = [{key: str(value)[:10000] for key, value in row.items() if type(value) in (str, int, float)
                      and not re.search(r"token|authorization|secret|api.?key", key, re.I)}
                     for row in rows[:10]]
        tables.append({"source": SOURCE_NAMES.get(key, key), "rows": [row for row in cells if row]})
        total = group.get("total") if isinstance(group, dict) else None
        has_more |= total > page * 10 if type(total) is int else len(rows) >= 10
    return {"tables": tables, "has_more": has_more}


def query_tianyan(data):
    query = data.query
    if any(ord(char) < 32 for char in query):
        raise StoreError("企业名称或信用代码中不能包含控制字符。", 422)
    args = ["--compact", "company", COMMANDS[data.mode]]
    if data.mode == "search":
        args += ["--pageNum", "1", "--pageSize", "5"]
    elif data.mode in TABLE_FIELDS:
        args += ["--pageNum", str(data.page), "--pageSize", "10"]
    result = _run(*args, "--", query)
    _check(result)
    try:
        raw = json.loads(result.stdout)
    except ValueError as error:
        raise StoreError("天眼 AI 返回格式无法读取。", 502) from error
    if isinstance(raw, list):
        raw = {"items": raw}
    if not isinstance(raw, dict):
        raise StoreError("天眼 AI 返回格式无法读取。", 502)
    if raw.get("error"):
        raise StoreError("天眼 AI 返回查询错误，请检查授权和额度。", 502)
    if data.mode == "search":
        payload = {"items": _search(raw)}
    elif data.mode == "registration":
        payload = {"registration": _registration(raw)}
    else:
        payload = _tables(raw, data.mode, data.page)
    return {**payload, "queried_at": dt.datetime.now().astimezone().isoformat(timespec="seconds")}


def tianyan_router():
    router = APIRouter(prefix="/api/registry/tianyan")

    @router.get("/status")
    def status():
        return {"installed": _command() is not None}

    @router.post("/query")
    def query(data: TianyanQuery):
        return query_tianyan(data)

    @router.post("/authorize")
    def authorize():
        result = _run("login", "--no-open", "--no-block")
        _check(result)
        output = result.stderr + result.stdout
        code = re.search(r"验证码[：:]\s*([A-Z0-9-]{5,16})", output, re.I)
        for url in re.findall(r"https://[^\s]+", output):
            parts = urlsplit(url)
            host = parts.hostname or ""
            if code and not parts.username and (host == "tianyancha.com" or host.endswith(".tianyancha.com")):
                return {"url": url, "code": code[1]}
        raise StoreError("天眼 AI 没有返回可识别的授权链接，请在本机完成 CLI 授权。", 502)

    @router.post("/resume")
    def resume():
        result = _run("login", "--resume", timeout=45)
        _check(result)
        return {"authorized": True}

    return router
