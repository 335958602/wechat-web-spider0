"""
智能增量爬取 + 自动导出Excel
================================
逻辑:
  1. 检查桌面Excel是否存在
  2. 爬取最新网页数据
  3. 对比: 无Excel→全量导出, 有Excel且相同→跳过, 有Excel且不同→增量更新
  4. 守护模式: 每4小时自动增量爬取

使用:
  python smart_run.py              # 一次性智能运行
  python smart_run.py --daemon     # 守护模式(4小时间隔)
  python smart_run.py --force      # 强制全量重新导出
  python smart_run.py --interval 7200  # 自定义守护间隔(秒)
"""

import os
import re
import sys
import time
import argparse
from datetime import datetime
from html import unescape

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

# 导入spider模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from spider import (
    ensure_cookie, fetch_page, test_cookie,
    log, _stop_mitmproxy, _set_proxy, DATA_DIR
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DESKTOP = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop")
BASE_URL = "https://beibeipiao.91kaquan.com"

# 爬取目标路径
TARGET_PAGES = ["/"]
EXCEL_FILENAME = "贝贝票商品数据.xlsx"
EXCEL_PATH = os.path.join(DESKTOP, EXCEL_FILENAME)

# 守护模式默认间隔: 4小时
DAEMON_INTERVAL = 4 * 3600


# ============================================================
# HTML 数据解析
# ============================================================

def html_unescape(s):
    return unescape(s.replace("&#128293;", "🔥").replace("&#x1f525;", "🔥"))


def parse_products(html):
    """从HTML提取分类+产品数据"""
    categories = []
    sections = re.findall(
        r'classify_body_\d+"[^>]*data-idx="(\d+)".*?'
        r'<span>(.*?)</span>.*?'
        r'<ul class="product_list">(.*?)</ul>',
        html, re.DOTALL
    )
    for cat_idx, cat_name_raw, products_html in sections:
        cat_name = html_unescape(cat_name_raw.strip())
        products = []
        for li_html in re.finditer(r'data-id="(\d+)"(.*?)</li>', products_html, re.DOTALL):
            pid = li_html.group(1)
            block = li_html.group(2)

            title_m = re.search(r'product_tile[^>]*>\s*(.*?)\s*</div>', block, re.DOTALL)
            title = html_unescape(title_m.group(1).strip()) if title_m else ""

            intro_m = re.search(r'product_intro[^>]*>\s*(.*?)\s*</div>', block, re.DOTALL)
            intro = html_unescape(intro_m.group(1).strip()) if intro_m else ""

            price_m = re.search(r'product_price[^>]*>(.*?)</div>', block, re.DOTALL)
            price_num = 0.0
            status = "未知"
            if price_m:
                pb = price_m.group(1)
                p = re.search(r'￥([\d.]+)', pb)
                if p:
                    price_num = float(p.group(1))
                if "今日已满" in pb:
                    status = "今日已满"
                elif "券码上传" in pb:
                    status = "可上传"
                elif price_num == 0:
                    status = "其他"

            img_m = re.search(r'<img[^>]+src="([^"]+)"', block)
            image = img_m.group(1) if img_m else ""
            if image and not image.startswith("http"):
                image = BASE_URL + image

            products.append({
                "id": int(pid),
                "title": title,
                "intro": intro,
                "price": price_num,
                "status": status,
                "image": image,
            })
        if products:
            categories.append({
                "name": cat_name,
                "idx": int(cat_idx),
                "products": products,
            })
    return categories


# ============================================================
# Excel 读取 / 对比 / 导出
# ============================================================

def read_existing_excel(path):
    """
    从已有Excel中读取商品数据，返回 dict: {product_id: {title, price, status, intro, category}}
    如果文件不存在返回 None
    """
    if not os.path.exists(path):
        return None
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb["商品总览"]
        existing = {}
        for row in ws.iter_rows(min_row=5, values_only=True):
            # 列: 序号, 分类, 商品名称, 回收价格, 状态, 备注说明, 商品ID
            if row[6] is None:
                continue
            pid = int(row[6])
            existing[pid] = {
                "category": row[1] or "",
                "title": row[2] or "",
                "price": row[3] or 0,
                "status": row[4] or "",
                "intro": row[5] or "",
            }
        wb.close()
        return existing
    except Exception as e:
        log(f"读取已有Excel失败: {e}", "warn")
        return None


def diff_data(existing, categories):
    """
    对比已有数据和新爬取的数据
    返回: (has_changes, new_ids, updated_ids, removed_ids, all_products_map)
    """
    new_map = {}
    for cat in categories:
        for prod in cat["products"]:
            new_map[prod["id"]] = {**prod, "category": cat["name"]}

    old_ids = set(existing.keys()) if existing else set()
    new_ids = set(new_map.keys())

    added = new_ids - old_ids
    removed = old_ids - new_ids

    updated = set()
    for pid in old_ids & new_ids:
        old = existing[pid]
        new = new_map[pid]
        if (old["title"] != new["title"] or
            old["price"] != new["price"] or
            old["status"] != new["status"] or
            old["intro"] != new["intro"]):
            updated.add(pid)

    has_changes = len(added) > 0 or len(updated) > 0 or len(removed) > 0
    return has_changes, added, updated, removed, new_map


def export_to_excel(categories, output_path):
    """生成格式化的Excel报表"""

    wb = Workbook()

    # ======== 样式 ========
    HEADER_FILL = PatternFill(start_color="2773CA", end_color="2773CA", fill_type="solid")
    HEADER_FONT = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
    DATA_FONT = Font(name="微软雅黑", size=10)
    PRICE_FONT = Font(name="微软雅黑", size=10, bold=True, color="CC0000")
    STATUS_FULL = Font(name="微软雅黑", size=10, color="999999")
    STATUS_OK = Font(name="微软雅黑", size=10, color="2773CA", bold=True)
    TITLE_FONT = Font(name="微软雅黑", size=16, bold=True, color="2773CA")
    SUBTITLE_FONT = Font(name="微软雅黑", size=10, color="666666")
    CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
    LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
    RIGHT = Alignment(horizontal="right", vertical="center")
    THIN_BORDER = Border(
        left=Side(style="thin", color="D0D0D0"),
        right=Side(style="thin", color="D0D0D0"),
        top=Side(style="thin", color="D0D0D0"),
        bottom=Side(style="thin", color="D0D0D0"),
    )
    ALT_ROW_FILL = PatternFill(start_color="F8F9FA", end_color="F8F9FA", fill_type="solid")
    # 新增行高亮
    NEW_ROW_FILL = PatternFill(start_color="E8F5E9", end_color="E8F5E9", fill_type="solid")
    UPDATED_FILL = PatternFill(start_color="FFF3E0", end_color="FFF3E0", fill_type="solid")

    # ======== Sheet 1: 商品总览 ========
    ws1 = wb.active
    ws1.title = "商品总览"

    total = sum(len(c["products"]) for c in categories)
    ws1.merge_cells("A1:G1")
    ws1["A1"] = "贝贝票 · 商品数据总览"
    ws1["A1"].font = TITLE_FONT
    ws1["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[1].height = 36

    ws1.merge_cells("A2:G2")
    ws1["A2"] = (
        f"数据来源: beibeipiao.91kaquan.com  |  "
        f"更新时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  |  "
        f"共 {total} 个商品"
    )
    ws1["A2"].font = SUBTITLE_FONT
    ws1["A2"].alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[2].height = 22

    headers = ["序号", "分类", "商品名称", "回收价格", "状态", "备注说明", "商品ID"]
    col_widths = [6, 14, 42, 12, 12, 38, 10]

    for ci, (h, w) in enumerate(zip(headers, col_widths), 1):
        cell = ws1.cell(row=4, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws1.column_dimensions[get_column_letter(ci)].width = w

    row = 5
    seq = 0
    for cat in categories:
        for prod in cat["products"]:
            seq += 1
            vals = [seq, cat["name"], prod["title"], prod["price"],
                    prod["status"], prod["intro"], prod["id"]]
            for ci, v in enumerate(vals, 1):
                cell = ws1.cell(row=row, column=ci, value=v)
                cell.border = THIN_BORDER
                if ci == 1:
                    cell.font = DATA_FONT
                    cell.alignment = CENTER
                elif ci == 2:
                    cell.font = DATA_FONT
                    cell.alignment = CENTER
                elif ci == 3:
                    cell.font = DATA_FONT
                    cell.alignment = LEFT
                elif ci == 4:
                    cell.font = PRICE_FONT
                    cell.alignment = RIGHT
                    cell.number_format = '￥#,##0.00'
                elif ci == 5:
                    cell.alignment = CENTER
                    cell.font = STATUS_FULL if prod["status"] == "今日已满" else STATUS_OK
                elif ci == 6:
                    cell.font = DATA_FONT
                    cell.alignment = LEFT
                elif ci == 7:
                    cell.font = DATA_FONT
                    cell.alignment = CENTER

                if seq % 2 == 0:
                    cell.fill = ALT_ROW_FILL

            ws1.row_dimensions[row].height = 22
            row += 1

    ws1.freeze_panes = "A5"
    ws1.auto_filter.ref = f"A4:G{row - 1}"

    # ======== Sheet 2: 分类汇总 ========
    ws2 = wb.create_sheet("分类汇总")

    ws2.merge_cells("A1:F1")
    ws2["A1"] = "分类统计汇总"
    ws2["A1"].font = TITLE_FONT
    ws2["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws2.row_dimensions[1].height = 36

    summary_headers = ["分类名称", "商品数量", "可上传", "今日已满", "其他", "均价(￥)"]
    summary_widths = [20, 12, 12, 12, 10, 14]

    for ci, (h, w) in enumerate(zip(summary_headers, summary_widths), 1):
        cell = ws2.cell(row=3, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws2.column_dimensions[get_column_letter(ci)].width = w

    row = 4
    for cat in sorted(categories, key=lambda c: len(c["products"]), reverse=True):
        prods = cat["products"]
        n_ok = sum(1 for p in prods if p["status"] == "可上传")
        n_full = sum(1 for p in prods if p["status"] == "今日已满")
        n_other = sum(1 for p in prods if p["status"] not in ("可上传", "今日已满"))
        prices = [p["price"] for p in prods if p["price"] > 0]
        avg_price = sum(prices) / len(prices) if prices else 0

        is_alt = row % 2 == 0
        vals = [cat["name"], len(prods), n_ok, n_full, n_other, avg_price]
        for ci, v in enumerate(vals, 1):
            cell = ws2.cell(row=row, column=ci, value=v)
            cell.font = DATA_FONT
            cell.alignment = CENTER
            cell.border = THIN_BORDER
            if is_alt:
                cell.fill = ALT_ROW_FILL
            if ci == 6:
                cell.number_format = '￥#,##0.00'
                cell.font = PRICE_FONT

        ws2.row_dimensions[row].height = 22
        row += 1

    ws2.freeze_panes = "A4"

    # ======== Sheet 3: 可上传商品 ========
    ws3 = wb.create_sheet("可上传商品")

    ws3.merge_cells("A1:E1")
    ws3["A1"] = "可上传商品列表"
    ws3["A1"].font = TITLE_FONT
    ws3["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws3.row_dimensions[1].height = 36

    ok_headers = ["序号", "分类", "商品名称", "回收价格", "备注说明"]
    ok_widths = [6, 14, 42, 12, 40]
    green_header = PatternFill(start_color="2E7D32", end_color="2E7D32", fill_type="solid")

    for ci, (h, w) in enumerate(zip(ok_headers, ok_widths), 1):
        cell = ws3.cell(row=3, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = green_header
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws3.column_dimensions[get_column_letter(ci)].width = w

    row = 4
    seq = 0
    for cat in categories:
        for prod in cat["products"]:
            if prod["status"] != "可上传":
                continue
            seq += 1
            is_alt = seq % 2 == 0
            vals = [seq, cat["name"], prod["title"], prod["price"], prod["intro"]]
            for ci, v in enumerate(vals, 1):
                cell = ws3.cell(row=row, column=ci, value=v)
                cell.font = DATA_FONT
                cell.alignment = CENTER if ci in (1, 2) else LEFT
                cell.border = THIN_BORDER
                if is_alt:
                    cell.fill = ALT_ROW_FILL
                if ci == 4:
                    cell.number_format = '￥#,##0.00'
                    cell.font = PRICE_FONT
                    cell.alignment = RIGHT
            ws3.row_dimensions[row].height = 22
            row += 1

    ws3.freeze_panes = "A4"
    ws3.auto_filter.ref = f"A3:E{row - 1}"

    # ======== Sheet 4: 更新日志 ========
    ws4 = wb.create_sheet("更新日志")

    ws4.merge_cells("A1:D1")
    ws4["A1"] = "数据更新记录"
    ws4["A1"].font = TITLE_FONT
    ws4["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws4.row_dimensions[1].height = 36

    log_headers = ["更新时间", "操作类型", "商品数量", "说明"]
    log_widths = [20, 12, 12, 50]
    for ci, (h, w) in enumerate(zip(log_headers, log_widths), 1):
        cell = ws4.cell(row=3, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws4.column_dimensions[get_column_letter(ci)].width = w

    # 如果已有旧Excel，先拷贝旧日志
    start_row = 4
    if os.path.exists(output_path):
        try:
            old_wb = load_workbook(output_path, read_only=True, data_only=True)
            if "更新日志" in old_wb.sheetnames:
                old_ws = old_wb["更新日志"]
                for old_row in old_ws.iter_rows(min_row=4, values_only=True):
                    if old_row[0] is None:
                        break
                    for ci, v in enumerate(old_row, 1):
                        cell = ws4.cell(row=start_row, column=ci, value=v)
                        cell.font = DATA_FONT
                        cell.alignment = CENTER if ci <= 3 else LEFT
                        cell.border = THIN_BORDER
                    start_row += 1
            old_wb.close()
        except Exception:
            pass

    # 写入本次记录
    total = sum(len(c["products"]) for c in categories)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_vals = [ts, "全量导出", total, f"共{len(categories)}个分类"]
    for ci, v in enumerate(log_vals, 1):
        cell = ws4.cell(row=start_row, column=ci, value=v)
        cell.font = DATA_FONT
        cell.alignment = CENTER if ci <= 3 else LEFT
        cell.border = THIN_BORDER

    ws4.freeze_panes = "A4"

    wb.save(output_path)
    return output_path


def incremental_export(categories, existing, added, updated, removed, new_map, output_path):
    """增量更新Excel（只更新变化的部分）"""
    total_new = sum(len(c["products"]) for c in categories)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 直接重新生成整个Excel（数据量小，全量重写更可靠）
    # 但在更新日志里记录增量信息
    wb = Workbook()

    HEADER_FILL = PatternFill(start_color="2773CA", end_color="2773CA", fill_type="solid")
    HEADER_FONT = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
    DATA_FONT = Font(name="微软雅黑", size=10)
    PRICE_FONT = Font(name="微软雅黑", size=10, bold=True, color="CC0000")
    STATUS_FULL = Font(name="微软雅黑", size=10, color="999999")
    STATUS_OK = Font(name="微软雅黑", size=10, color="2773CA", bold=True)
    TITLE_FONT = Font(name="微软雅黑", size=16, bold=True, color="2773CA")
    SUBTITLE_FONT = Font(name="微软雅黑", size=10, color="666666")
    CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
    LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
    RIGHT = Alignment(horizontal="right", vertical="center")
    THIN_BORDER = Border(
        left=Side(style="thin", color="D0D0D0"),
        right=Side(style="thin", color="D0D0D0"),
        top=Side(style="thin", color="D0D0D0"),
        bottom=Side(style="thin", color="D0D0D0"),
    )
    ALT_ROW_FILL = PatternFill(start_color="F8F9FA", end_color="F8F9FA", fill_type="solid")
    NEW_ROW_FILL = PatternFill(start_color="E8F5E9", end_color="E8F5E9", fill_type="solid")
    UPD_ROW_FILL = PatternFill(start_color="FFF3E0", end_color="FFF3E0", fill_type="solid")

    # ======== Sheet 1: 商品总览（标记新增/变更） ========
    ws1 = wb.active
    ws1.title = "商品总览"

    ws1.merge_cells("A1:G1")
    ws1["A1"] = "贝贝票 · 商品数据总览"
    ws1["A1"].font = TITLE_FONT
    ws1["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[1].height = 36

    change_summary = []
    if added:
        change_summary.append(f"新增{len(added)}个")
    if updated:
        change_summary.append(f"变更{len(updated)}个")
    if removed:
        change_summary.append(f"移除{len(removed)}个")

    change_str = " | ".join(change_summary) if change_summary else "无变化"
    ws1.merge_cells("A2:G2")
    ws1["A2"] = (
        f"数据来源: beibeipiao.91kaquan.com  |  "
        f"更新时间: {ts}  |  "
        f"共 {total_new} 个商品  |  "
        f"本次: {change_str}"
    )
    ws1["A2"].font = SUBTITLE_FONT
    ws1["A2"].alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[2].height = 22

    headers = ["序号", "分类", "商品名称", "回收价格", "状态", "备注说明", "商品ID"]
    col_widths = [6, 14, 42, 12, 12, 38, 10]

    for ci, (h, w) in enumerate(zip(headers, col_widths), 1):
        cell = ws1.cell(row=4, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws1.column_dimensions[get_column_letter(ci)].width = w

    row = 5
    seq = 0
    for cat in categories:
        for prod in cat["products"]:
            seq += 1
            pid = prod["id"]
            is_new = pid in added
            is_updated = pid in updated

            vals = [seq, cat["name"], prod["title"], prod["price"],
                    prod["status"], prod["intro"], pid]
            for ci, v in enumerate(vals, 1):
                cell = ws1.cell(row=row, column=ci, value=v)
                cell.border = THIN_BORDER
                if ci == 1:
                    cell.font = DATA_FONT
                    cell.alignment = CENTER
                elif ci == 2:
                    cell.font = DATA_FONT
                    cell.alignment = CENTER
                elif ci == 3:
                    cell.font = Font(name="微软雅黑", size=10, bold=is_new)
                    cell.alignment = LEFT
                elif ci == 4:
                    cell.font = PRICE_FONT
                    cell.alignment = RIGHT
                    cell.number_format = '￥#,##0.00'
                elif ci == 5:
                    cell.alignment = CENTER
                    cell.font = STATUS_FULL if prod["status"] == "今日已满" else STATUS_OK
                elif ci == 6:
                    cell.font = DATA_FONT
                    cell.alignment = LEFT
                elif ci == 7:
                    cell.font = DATA_FONT
                    cell.alignment = CENTER

                # 高亮变更行
                if is_new:
                    cell.fill = NEW_ROW_FILL
                elif is_updated:
                    cell.fill = UPD_ROW_FILL
                elif seq % 2 == 0:
                    cell.fill = ALT_ROW_FILL

            ws1.row_dimensions[row].height = 22
            row += 1

    ws1.freeze_panes = "A5"
    ws1.auto_filter.ref = f"A4:G{row - 1}"

    # ======== Sheet 2: 分类汇总 ========
    ws2 = wb.create_sheet("分类汇总")
    ws2.merge_cells("A1:F1")
    ws2["A1"] = "分类统计汇总"
    ws2["A1"].font = TITLE_FONT
    ws2["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws2.row_dimensions[1].height = 36

    summary_headers = ["分类名称", "商品数量", "可上传", "今日已满", "其他", "均价(￥)"]
    summary_widths = [20, 12, 12, 12, 10, 14]

    for ci, (h, w) in enumerate(zip(summary_headers, summary_widths), 1):
        cell = ws2.cell(row=3, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws2.column_dimensions[get_column_letter(ci)].width = w

    row = 4
    for cat in sorted(categories, key=lambda c: len(c["products"]), reverse=True):
        prods = cat["products"]
        n_ok = sum(1 for p in prods if p["status"] == "可上传")
        n_full = sum(1 for p in prods if p["status"] == "今日已满")
        n_other = sum(1 for p in prods if p["status"] not in ("可上传", "今日已满"))
        prices = [p["price"] for p in prods if p["price"] > 0]
        avg_price = sum(prices) / len(prices) if prices else 0

        is_alt = row % 2 == 0
        vals = [cat["name"], len(prods), n_ok, n_full, n_other, avg_price]
        for ci, v in enumerate(vals, 1):
            cell = ws2.cell(row=row, column=ci, value=v)
            cell.font = DATA_FONT
            cell.alignment = CENTER
            cell.border = THIN_BORDER
            if is_alt:
                cell.fill = ALT_ROW_FILL
            if ci == 6:
                cell.number_format = '￥#,##0.00'
                cell.font = PRICE_FONT
        ws2.row_dimensions[row].height = 22
        row += 1
    ws2.freeze_panes = "A4"

    # ======== Sheet 3: 可上传商品 ========
    ws3 = wb.create_sheet("可上传商品")
    ws3.merge_cells("A1:E1")
    ws3["A1"] = "可上传商品列表"
    ws3["A1"].font = TITLE_FONT
    ws3["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws3.row_dimensions[1].height = 36

    ok_headers = ["序号", "分类", "商品名称", "回收价格", "备注说明"]
    ok_widths = [6, 14, 42, 12, 40]
    green_header = PatternFill(start_color="2E7D32", end_color="2E7D32", fill_type="solid")

    for ci, (h, w) in enumerate(zip(ok_headers, ok_widths), 1):
        cell = ws3.cell(row=3, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = green_header
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws3.column_dimensions[get_column_letter(ci)].width = w

    row = 4
    seq = 0
    for cat in categories:
        for prod in cat["products"]:
            if prod["status"] != "可上传":
                continue
            seq += 1
            is_alt = seq % 2 == 0
            vals = [seq, cat["name"], prod["title"], prod["price"], prod["intro"]]
            for ci, v in enumerate(vals, 1):
                cell = ws3.cell(row=row, column=ci, value=v)
                cell.font = DATA_FONT
                cell.alignment = CENTER if ci in (1, 2) else LEFT
                cell.border = THIN_BORDER
                if is_alt:
                    cell.fill = ALT_ROW_FILL
                if ci == 4:
                    cell.number_format = '￥#,##0.00'
                    cell.font = PRICE_FONT
                    cell.alignment = RIGHT
            ws3.row_dimensions[row].height = 22
            row += 1
    ws3.freeze_panes = "A4"
    ws3.auto_filter.ref = f"A3:E{row - 1}"

    # ======== Sheet 4: 更新日志 ========
    ws4 = wb.create_sheet("更新日志")
    ws4.merge_cells("A1:D1")
    ws4["A1"] = "数据更新记录"
    ws4["A1"].font = TITLE_FONT
    ws4["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws4.row_dimensions[1].height = 36

    log_headers = ["更新时间", "操作类型", "商品数量", "说明"]
    log_widths = [20, 12, 12, 50]
    for ci, (h, w) in enumerate(zip(log_headers, log_widths), 1):
        cell = ws4.cell(row=3, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws4.column_dimensions[get_column_letter(ci)].width = w

    start_row = 4
    if os.path.exists(output_path):
        try:
            old_wb = load_workbook(output_path, read_only=True, data_only=True)
            if "更新日志" in old_wb.sheetnames:
                old_ws = old_wb["更新日志"]
                for old_row in old_ws.iter_rows(min_row=4, values_only=True):
                    if old_row[0] is None:
                        break
                    for ci, v in enumerate(old_row, 1):
                        cell = ws4.cell(row=start_row, column=ci, value=v)
                        cell.font = DATA_FONT
                        cell.alignment = CENTER if ci <= 3 else LEFT
                        cell.border = THIN_BORDER
                    start_row += 1
            old_wb.close()
        except Exception:
            pass

    op_type = "增量更新"
    detail_parts = []
    if added:
        detail_parts.append(f"+{len(added)}新增")
    if updated:
        detail_parts.append(f"~{len(updated)}变更")
    if removed:
        detail_parts.append(f"-{len(removed)}移除")
    detail = ", ".join(detail_parts) if detail_parts else "无变化"

    log_vals = [ts, op_type, total_new, detail]
    for ci, v in enumerate(log_vals, 1):
        cell = ws4.cell(row=start_row, column=ci, value=v)
        cell.font = DATA_FONT
        cell.alignment = CENTER if ci <= 3 else LEFT
        cell.border = THIN_BORDER

    ws4.freeze_panes = "A4"

    wb.save(output_path)
    return output_path


# ============================================================
# 智能运行核心
# ============================================================

def smart_run(force=False):
    """
    智能运行一次:
    1. 爬取最新页面
    2. 解析数据
    3. 对比已有Excel
    4. 增量/全量导出
    返回: True=有更新或首次, False=无变化
    """
    log("检查Cookie...")
    if not ensure_cookie():
        log("无法获取有效Cookie，退出", "err")
        return False

    # 爬取首页
    log(f"爬取首页...")
    html, ok = fetch_page("/")
    if not ok or not html:
        log("爬取首页失败", "err")
        return False

    # 解析新数据
    categories = parse_products(html)
    total = sum(len(c["products"]) for c in categories)
    log(f"解析完成: {len(categories)} 个分类, {total} 个商品", "ok")

    if not categories:
        log("未解析到商品数据", "err")
        return False

    # 检查已有Excel
    existing = read_existing_excel(EXCEL_PATH)

    if existing is None or force:
        # 首次 / 强制全量
        mode = "全量导出(强制)" if force else "首次全量导出"
        log(f"{mode}: {total} 个商品 → {EXCEL_PATH}")
        export_to_excel(categories, EXCEL_PATH)
        log(f"Excel已保存到桌面", "ok")
        return True

    # 增量对比
    has_changes, added, updated, removed, new_map = diff_data(existing, categories)

    if not has_changes:
        log(f"数据无变化 ({total} 个商品)，跳过更新", "ok")
        return False

    # 有变化 → 增量更新
    parts = []
    if added:
        parts.append(f"新增{len(added)}个")
    if updated:
        parts.append(f"变更{len(updated)}个")
    if removed:
        parts.append(f"移除{len(removed)}个")
    log(f"检测到变化: {', '.join(parts)}", "warn")

    incremental_export(categories, existing, added, updated, removed, new_map, EXCEL_PATH)
    log(f"增量更新已保存到桌面", "ok")
    return True


def daemon_mode(interval):
    """守护模式: 每隔interval秒自动增量爬取"""
    hours = interval / 3600
    log(f"守护模式启动 (每 {hours:.1f} 小时自动增量爬取)")
    log(f"Excel路径: {EXCEL_PATH}")

    cycle = 0
    while True:
        cycle += 1
        log(f"═══════ 第 {cycle} 轮 ═══════")
        try:
            changed = smart_run()
            if changed:
                log(f"第 {cycle} 轮: 数据已更新", "ok")
            else:
                log(f"第 {cycle} 轮: 无变化", "info")
        except Exception as e:
            log(f"第 {cycle} 轮异常: {e}", "err")

        next_time = datetime.fromtimestamp(time.time() + interval).strftime("%H:%M:%S")
        log(f"下一轮在 {interval}秒 后 ({next_time}), Ctrl+C 停止")
        try:
            time.sleep(interval)
        except KeyboardInterrupt:
            log("用户中断，退出守护模式")
            break


# ============================================================
# 主程序
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="智能增量爬虫 - 自动检测变化，增量更新Excel",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--daemon", "-d", action="store_true",
                        help="守护模式，每4小时自动增量爬取")
    parser.add_argument("--interval", "-i", type=int, default=DAEMON_INTERVAL,
                        help=f"守护模式间隔秒数 (默认: {DAEMON_INTERVAL})")
    parser.add_argument("--force", "-f", action="store_true",
                        help="强制全量重新导出Excel")

    args = parser.parse_args()

    print("╔══════════════════════════════════════════════╗")
    print("║   智能增量爬虫 · 自动检测 + 增量更新         ║")
    print("║   beibeipiao.91kaquan.com                    ║")
    print("╚══════════════════════════════════════════════╝\n")

    if args.daemon:
        daemon_mode(args.interval)
    else:
        smart_run(force=args.force)

    print()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("已停止")
    finally:
        _stop_mitmproxy()
        _set_proxy(False)
