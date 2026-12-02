"""
抓取 Visa Bulletin 并输出到 ../data/ 目录的 JSON 文件。
运行：python scraper.py [--history N]
"""

import re
import json
import os
import argparse
import sys
import tempfile
import requests
from datetime import date, datetime, timezone
from bs4 import BeautifulSoup

BASE_URL = "https://travel.state.gov"
BULLETIN_INDEX = f"{BASE_URL}/content/travel/en/legal/visa-law0/visa-bulletin.html"
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")

MONTH_MAP = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}

COUNTRY_ALIASES = {
    "ALL CHARGEABILITY": "ROW",
    "CHINA": "China",
    "INDIA": "India",
    "MEXICO": "Mexico",
    "PHILIPPINES": "Philippines",
}

# 表头第一格关键词 → 分类模式
FAMILY_HEADER   = "FAMILY"
EMPLOYMENT_HEADER = "EMPLOYMENT"

# 类别名称映射（大写匹配前缀）
EB_CATEGORIES = {
    "1ST": "EB1", "2ND": "EB2", "3RD": "EB3",
    "OTHER WORKERS": "EB3-OW",
    "4TH": "EB4",
    "CERTAIN RELIGIOUS": "EB4-R",
    "5TH": "EB5",
    "TARGETED EMPLOYMENT": "EB5-TEA",
    "SET-ASIDE": "EB5-TEA",
    "UNRESERVED": "EB5-UR",
}

FB_CATEGORIES = {
    "F1": "F1", "F2A": "F2A", "F2B": "F2B", "F3": "F3", "F4": "F4",
}


def parse_date(raw: str) -> str | None:
    raw = raw.strip().upper().replace("\xa0", "")
    if raw in ("C", "CURRENT"):
        return "Current"
    if raw in ("U", "UNAVAILABLE", ""):
        return None
    m = re.match(r"(\d{2})([A-Z]{3})(\d{2,4})", raw)
    if not m:
        return None
    day, mon, yr = m.groups()
    year = int(yr) if len(yr) == 4 else 2000 + int(yr)
    month = MONTH_MAP.get(mon)
    if not month:
        return None
    return f"{year:04d}-{month:02d}-{int(day):02d}"


def normalize_country(raw: str) -> str:
    raw = re.sub(r"\s+", " ", raw).strip().upper()
    for key, val in COUNTRY_ALIASES.items():
        if raw.startswith(key):
            return val
    return raw.title()


def normalize_category(raw: str, is_employment: bool) -> str | None:
    raw = re.sub(r"\s+", " ", raw).strip().upper()
    if is_employment and raw.startswith("5TH"):
        for label, category in (("RURAL", "EB5-RURAL"), ("HIGH UNEMPLOYMENT", "EB5-HIGH-UNEMPLOYMENT"),
                                ("INFRASTRUCTURE", "EB5-INFRASTRUCTURE")):
            if label in raw:
                return category
    src = EB_CATEGORIES if is_employment else FB_CATEGORIES
    for key, val in src.items():
        if raw.startswith(key):
            return val
    return None


def detect_chart_type(table) -> str:
    """向上搜索文本节点，找 FINAL ACTION / DATES FOR FILING"""
    for text_node in table.find_all_previous(string=True):
        txt = text_node.strip().upper()
        if not txt:
            continue
        if "FINAL ACTION" in txt:
            return "A"
        if "DATE FOR FILING" in txt or "DATES FOR FILING" in txt:
            return "B"
        # 遇到另一个表格类型标题就停止
        if "EMPLOYMENT-BASED" in txt or "FAMILY-SPONSORED" in txt:
            break
    return "A"


def parse_table(table, is_employment: bool) -> list[dict]:
    rows = table.find_all("tr")
    if len(rows) < 2:
        return []

    header_cells = [td.get_text(" ", strip=True) for td in rows[0].find_all(["td", "th"])]
    # 第一格是类型标签（Family-Sponsored / Employment-based），跳过
    countries = [normalize_country(c) for c in header_cells[1:]]

    entries = []
    for row in rows[1:]:
        cells = [td.get_text(" ", strip=True) for td in row.find_all(["td", "th"])]
        if not cells:
            continue
        category = normalize_category(cells[0], is_employment)
        if not category:
            continue
        for i, country in enumerate(countries):
            if i + 1 >= len(cells):
                break
            entries.append({
                "category": category,
                "country": country,
                "cutoff_date": parse_date(cells[i + 1]),
            })
    return entries


def get_bulletin_urls() -> list[dict]:
    resp = requests.get(BULLETIN_INDEX, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    seen, urls = set(), []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "visa-bulletin-for" in href.lower():
            full = href if href.startswith("http") else BASE_URL + href
            if full not in seen:
                seen.add(full)
                urls.append({"url": full, "text": a.get_text(strip=True)})

    # 索引页链接顺序不保证按时间排列（adoption.state.gov 镜像会把某些月份排在前面），
    # 这里按公告的 年-月 从新到旧排序，保证 --history N 取到的是最新的 N 期。
    def sort_key(item):
        m = re.search(r"visa-bulletin-for-(\w+)-(\d{4})", item["url"])
        if not m:
            return (0, 0)
        return (int(m.group(2)), MONTH_MAP.get(m.group(1).upper()[:3], 0))

    urls.sort(key=sort_key, reverse=True)
    if not urls:
        raise ValueError("官方索引未返回公告链接（可能为错误页）")
    return urls


# 公告正文里，字母小节（C. D. E. …）之后的这些字样表示已经进到页脚 / 弹窗，停止抓取
NOTICE_STOP_MARKERS = (
    "Department of State Publication", "External Link", "You are about to leave",
    "CA/VO:", "Travel.State.Gov", "Congressional Liaison",
)


def extract_notices(soup) -> list[dict]:
    """抓公告尾部的字母小节（C. AVAILABILITY… / E. EB-1 India / F. EB-2 …），
    这些是决定类别走向的政策提示，比表格数字更早给信号。返回 [{letter, title, text}]。

    结构：`C.` 单独一行 → 下一行是标题 → 之后是正文，直到下一个 `字母.` 行或页脚标记。
    只在 DV 抽签章节之后找，避开前面表格用的 A./B.。
    """
    text = soup.get_text("\n").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    lines = [ln for ln in (x.strip() for x in text.split("\n")) if ln]

    start = 0
    for i, ln in enumerate(lines):
        up = ln.upper()
        if ("DIVERSITY IMMIGRANT" in up and "DV" in up) or ("203(C)" in up and "55,000" in up):
            start = i
            break

    notices, i, n = [], start, len(lines)
    while i < n:
        m = re.match(r"^([C-Z])\.$", lines[i])
        if not m or i + 1 >= n:
            i += 1
            continue
        letter, title = m.group(1), lines[i + 1]
        body, j = [], i + 2
        while j < n:
            if re.match(r"^([C-Z])\.$", lines[j]) or any(s in lines[j] for s in NOTICE_STOP_MARKERS):
                break
            body.append(lines[j])
            j += 1
        joined = re.sub(r"\s+([,.)])", r"\1", " ".join(body)).strip()
        if title and joined and len(title) < 200:
            notices.append({"letter": letter, "title": title, "text": joined})
        i = j
    return notices


def nest_entries(entries: list[dict]) -> dict:
    """把扁平的 [{category, country, cutoff_date}] 折叠成 {类别: {国家: 值}} 两层对象，
    方便前端 / 预测直接寻址（data.final_action['EB4']['China']），不用再遍历 find。"""
    out: dict = {}
    for e in entries:
        out.setdefault(e["category"], {})[e["country"]] = e["cutoff_date"]
    return out


def parse_bulletin_page(url: str) -> dict | None:
    m = re.search(r"visa-bulletin-for-(\w+)-(\d{4})", url)
    if not m:
        return None
    month_name, year = m.group(1).upper(), int(m.group(2))
    month = MONTH_MAP.get(month_name[:3])
    if not month:
        return None

    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    result = {"year": year, "month": month, "url": url, "chart_a": [], "chart_b": []}

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if len(rows) < 4:
            continue
        header_cells = [td.get_text(" ", strip=True).upper() for td in rows[0].find_all(["td", "th"])]
        if not header_cells:
            continue

        first = header_cells[0]
        if FAMILY_HEADER in first:
            is_employment = False
        elif EMPLOYMENT_HEADER in first:
            is_employment = True
        else:
            continue

        chart_type = detect_chart_type(table)
        entries = parse_table(table, is_employment)

        if chart_type == "A":
            result["chart_a"].extend(entries)
        else:
            result["chart_b"].extend(entries)

    # 扁平数组保留（前端旧逻辑、notifier 都还在用），额外产出嵌套结构：
    #   final_action = Chart A（终裁日期）  filing = Chart B（可递交日期）
    # 值仍是三态：日期字符串 / "Current" / null。
    result["final_action"] = nest_entries(result["chart_a"])
    result["filing"] = nest_entries(result["chart_b"])
    result["notices"] = extract_notices(soup)
    validate_bulletin(result)
    result["source"] = {"type": "official", "url": url}

    return result


def validate_bulletin(data):
    """拒绝登录/封锁/空表页面，不将缺失表格误写成不可用排期。"""
    for chart in ("chart_a", "chart_b"):
        entries = data.get(chart, [])
        keys = {(e["category"], e["country"]) for e in entries}
        required = {(cat, country) for cat in ("EB1", "EB2", "EB3", "EB4", "F1", "F2A", "F2B", "F3", "F4")
                    for country in ("ROW", "China", "India", "Mexico", "Philippines")}
        if len(keys) != len(entries) or not required <= keys:
            raise ValueError(f"公告 {chart} 缺失必要类别/国家，拒绝写入")
        for entry in entries:
            value = entry["cutoff_date"]
            if value is not None and value != "Current":
                if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    raise ValueError(f"公告 {chart} 包含无效日期")
                date.fromisoformat(value)


def atomic_json(path, data):
    """同目录替换，避免API读到写了一半的JSON。"""
    fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_bulletin(data: dict) -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    filename = f"bulletin_{data['year']}_{data['month']:02d}.json"
    path = os.path.join(DATA_DIR, filename)
    atomic_json(path, data)
    print(f"  已保存: {filename}  (A:{len(data['chart_a'])} B:{len(data['chart_b'])})")
    return path


def rebuild_index(data_changed=False):
    files = sorted(
        [f for f in os.listdir(DATA_DIR) if f.startswith("bulletin_") and f.endswith(".json")],
        reverse=True,
    )
    index = []
    for fname in files:
        path = os.path.join(DATA_DIR, fname)
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        # 顺手给老快照补上嵌套结构（早于本次改动抓的文件没有 final_action / filing）
        if "final_action" not in d or "filing" not in d:
            d["final_action"] = nest_entries(d.get("chart_a", []))
            d["filing"] = nest_entries(d.get("chart_b", []))
            atomic_json(path, d)
        index.append({"year": d["year"], "month": d["month"], "file": fname})

    path = os.path.join(DATA_DIR, "index.json")
    old = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    if data_changed or old.get("bulletins") != index:
        atomic_json(path, {"bulletins": index, "updated_at": datetime.now(timezone.utc).isoformat()})
    print(f"index.json 已更新，共 {len(index)} 期")

    ensure_uscis_charts_stub()


def ensure_uscis_charts_stub():
    """USCIS 每月决定境内 I-485 用哪张表，这是独立于签证公告的信息、无法从公告抓，
    只能手动维护。这里只保证文件存在（不覆盖已有内容），免得前端 / API 404。"""
    path = os.path.join(DATA_DIR, "uscis_charts.json")
    if os.path.exists(path):
        return
    stub = {
        "_note": "手动维护。每月 USCIS 在 https://www.uscis.gov/visabulletininfo 公布后更新。"
                 "A = Final Action Dates, B = Dates for Filing。",
        "updated": None, "month": None, "family": None, "employment": None,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(stub, f, ensure_ascii=False, indent=2)
    print("已创建 uscis_charts.json 占位文件（需手动填写）")


def get_latest_from_index():
    """读取当前 index.json 里记录的最新一期 (year, month)，没有则返回 None。"""
    path = os.path.join(DATA_DIR, "index.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        idx = json.load(f)
    bulletins = idx.get("bulletins", [])
    return (bulletins[0]["year"], bulletins[0]["month"]) if bulletins else None


def main(argv=None):
    global DATA_DIR
    parser = argparse.ArgumentParser()
    parser.add_argument("--history", type=int, default=1,
                        help="抓取最近 N 期（默认 1）")
    parser.add_argument("--no-notify", action="store_true", help="只更新数据，不发送邮件")
    parser.add_argument("--data-dir", default=DATA_DIR, help="隔离数据目录（测试/验收用）")
    parser.add_argument("--official-only", action="store_true", help="禁用CC0社区存档备用来源")
    args = parser.parse_args(argv)
    if not 1 <= args.history <= 120:
        parser.error("--history 必须为1到120")
    DATA_DIR = os.path.abspath(args.data_dir)

    os.makedirs(DATA_DIR, exist_ok=True)
    old_latest = get_latest_from_index()

    try:
        try:
            urls = get_bulletin_urls()
            bulletins = [parse_bulletin_page(item["url"]) for item in urls[:args.history]]
            if not bulletins or any(b is None for b in bulletins):
                raise ValueError("未获得有效公告")
            # 官方索引可能可访问但未及时更新；不能让旧索引阻止备用来源核查。
            latest = max((b["year"], b["month"]) for b in bulletins)
            now = datetime.now(timezone.utc)
            if latest < (now.year, now.month):
                raise ValueError("官方索引最新公告早于当前月份")
        except (requests.RequestException, ValueError) as error:
            print(f"官方来源不可用：{error}", file=sys.stderr)
            if args.official_only:
                raise
            from bulletin_source import fetch_archived_bulletins
            bulletins = fetch_archived_bulletins(args.history)
            print("使用CC0社区存档（非官方镜像）；公告正文提示未包含，须查看官方原文。")

        # 所选月份全部验证成功后才写盘；来源/解析失败不更新旧数据或时间。
        for data in bulletins:
            validate_bulletin(data)
        changed = False
        for data in bulletins:
            path = os.path.join(DATA_DIR, f"bulletin_{data['year']}_{data['month']:02d}.json")
            previous = None
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    previous = json.load(f)
            fields = ("chart_a", "chart_b", "notices", "notices_available")
            if previous is None or any(previous.get(k) != data.get(k) for k in fields):
                save_bulletin(data)
                changed = True
        rebuild_index(data_changed=changed)
    except (requests.RequestException, ValueError, OSError, RuntimeError) as error:
        print(f"抓取失败：{error}", file=sys.stderr)
        return 2

    new_latest = get_latest_from_index()
    if not args.no_notify and new_latest and new_latest != old_latest:
        try:
            import notifier
            notifier.DATA_DIR = DATA_DIR
            notifier.notify_new_bulletin(*new_latest)
        except Exception as e:
            print(f"通知模块调用失败（不影响抓取结果）：{e}")

    print("完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
