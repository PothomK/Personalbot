"""CLI-Anything registry sources and entry normalization adapted from nanobot
(vendor/nanobot-LICENSE.txt). Only fixed, supported install strategies reach the guest.
"""
import json
import re
import shlex
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import public_http
from project import Notice
from storage import db

SOURCES = {
    "CLI-Anything": "https://hkuds.github.io/CLI-Anything/registry.json",
    "CLI-Anything Public": "https://hkuds.github.io/CLI-Anything/public_registry.json",
    "nanobot-extension": "https://raw.githubusercontent.com/Re-bin/nanobot-extension/main/registry.json",
}
NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}", re.ASCII | re.I)
PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9_.-]*/)?[a-z0-9][a-z0-9_.-]*", re.ASCII | re.I)
PIP_SOURCE = re.compile(r"git\+https://github\.com/[\w.-]+/[\w.-]+(?:@[\w./-]+)?(?:#subdirectory=[\w./-]+)?", re.ASCII)

# Useful without a registry connection. Bundled entries only check the selected image.
STARTERS = [
    dict(name="python", display_name="Python", entry_point="python3", package_manager="bundled",
         description="在项目副本中分析数据、检查脚本。", requires="带 Python 3 的工具链镜像",
         example="@python 显示当前 Python 版本。"),
    dict(name="csvkit", display_name="CSV 数据统计", entry_point="csvstat", install_cmd="pip install csvkit",
         description="统计 CSV 的行数、列类型和缺失值。", requires="Python 3、venv 和 pip",
         example="@csvkit 找到项目中的一个 CSV 文件，统计每列有多少空值。"),
    dict(name="ruff", display_name="Python 代码检查", entry_point="ruff", install_cmd="pip install ruff",
         description="检查 Python 项目并解释代码问题。", requires="Python 3、venv 和 pip",
         example="@ruff 检查当前项目的 Python 代码，列出前三个问题。"),
]


def short(value, limit):
    return value[:limit].strip() if isinstance(value, str) else ""


def install_recipe(row):
    manager = short(row.get("package_manager"), 32).lower()
    raw = short(row.get("install_cmd"), 2048)
    if manager == "bundled" or row.get("install_strategy") == "bundled":
        return "bundled", ""
    package = short(row.get("npm_package"), 200)
    if (manager == "npm" or package) and PACKAGE.fullmatch(package):
        return "npm", package
    try:
        tokens = shlex.split(raw)
    except ValueError:
        return "", ""
    if tokens[:2] == ["pip", "install"] or tokens[:2] == ["pip3", "install"]:
        tokens = tokens[2:]
    elif tokens[:4] in (["python3", "-m", "pip", "install"], ["python", "-m", "pip", "install"]):
        tokens = tokens[4:]
    elif tokens[:3] == ["uv", "tool", "install"]:
        tokens = tokens[3:]
    else:
        return "", ""
    packages = [v for v in tokens if v not in ("-U", "--upgrade", "--user")]
    if len(packages) == 1 and (NAME.fullmatch(packages[0]) or PIP_SOURCE.fullmatch(packages[0])):
        return "pip", packages[0]
    return "", ""


def normalize(row, source):
    name = short(row.get("name"), 256).lower()
    if not NAME.fullmatch(name):
        return None
    command = short(row.get("entry_point"), 256)
    strategy, package = install_recipe(row)
    supported = bool(strategy and NAME.fullmatch(command))
    requirements = short(row.get("requires"), 400)
    return dict(name=name, title=short(row.get("display_name"), 100) or name, command=command,
                description=short(row.get("description"), 600), source=source, requirements=requirements,
                supported=supported, reason="" if supported else "此安装方式或入口程序暂不支持当前 Linux 隔离环境。",
                strategy=strategy, package=package,
                example=short(row.get("example"), 280) if source == "Personalbot" else f"@{name} 显示帮助并用中文说明常用操作。")


def registry_rows(source):
    body, _, _, _ = public_http.get(SOURCES[source], limit=4*1024*1024)
    rows = json.loads(body)["clis"]
    if not isinstance(rows, list) or not rows or len(rows) > 10000:
        raise ValueError("无效的 CLI 目录")
    fields = ("name", "display_name", "description", "entry_point", "package_manager", "npm_package",
              "install_cmd", "install_strategy", "requires")
    projected = [{k: short(r[k], 2048) for k in fields if isinstance(r.get(k), str)}
                 for r in rows if isinstance(r, dict) and NAME.fullmatch(short(r.get("name"), 256))]
    if not projected:
        raise ValueError("CLI 目录缺少有效条目")
    return projected


def fetch(source):
    try:
        projected = registry_rows(source)
        with db() as c:
            c.execute("insert or replace into settings values(?,?)",
                      ("cli-catalog:" + source, json.dumps(projected)))
    except (Notice, ValueError, KeyError, TypeError):
        return f"{source} 目录更新失败，继续显示本地已有的条目。"
    return ""


def refresh():
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        return [warning for warning in pool.map(fetch, SOURCES) if warning]


@lru_cache(maxsize=1)
def bundled_catalog():
    return json.loads(Path(__file__).with_name("cli_registry.json").read_text(encoding="utf-8"))


def entries(c):
    result = {row["name"]: normalize(row, "Personalbot") for row in STARTERS}
    # Some public entries only override the description of a harness entry.
    raw = {}
    for source in SOURCES:
        cached = c.execute("select value from settings where name=?", ("cli-catalog:" + source,)).fetchone()
        for row in json.loads(cached[0]) if cached else bundled_catalog()[source]:
            name = row["name"].lower()
            previous = raw.get(name, {})
            raw[name] = {**previous, **row, "source": source}
    for row in raw.values():
        entry = normalize(row, row["source"])
        if entry:
            result.setdefault(entry["name"], entry)
    return result
