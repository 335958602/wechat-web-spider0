"""
导出Excel报表 - 贝贝票商品数据
================================
从已爬取的HTML中提取商品数据，按分类整理，生成格式化的Excel报表
"""

import os
import re
from datetime import datetime
from html import unescape

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side, numbers
from openpyxl.utils import get_column_letter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
FETCH_DIR = os.path.join(SCRIPT_DIR, "spider_output", "fetched_pages")
DESKTOP = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop")
BASE_URL = "https://beibeipiao.91kaquan.com"


def html_unescape(s):
    """HTML实体解码"""
    return unescape(s.replace("&#128293;", "🔥").replace("&#x1f525;", "🔥"))


def parse_products(html):
    """
    从HTML中提取分类+产品数据
    返回: [(分类名, 分类ID, [产品列表])]
    每个产品: {id, title, intro, price, status, image}
    """
    categories = []

    # 按分类区块解析
    sections = re.findall(
        r'classify_body_\d+"[^>]*data-idx="(\d+)".*?'
        r'<span>(.*?)</span>.*?'
        r'<ul class="product_list">(.*?)</ul>',
        html, re.DOTALL
    )

    for cat_idx, cat_name_raw, products_html in sections:
        cat_name = html_unescape(cat_name_raw.strip())

        # 提取该分类下所有产品
        products = []
        # 按li切分
        li_items = re.findall(
            r'data-id="(\d+)".*?</li>',
            products_html, re.DOTALL
        )

        for li_html in re.finditer(r'data-id="(\d+)"(.*?)</li>', products_html, re.DOTALL):
            pid = li_html.group(1)
            block = li_html.group(2)

            # 产品名
            title_m = re.search(r'product_tile[^>]*>\s*(.*?)\s*</div>', block, re.DOTALL)
            title = html_unescape(title_m.group(1).strip()) if title_m else ""

            # 简介
            intro_m = re.search(r'product_intro[^>]*>\s*(.*?)\s*</div>', block, re.DOTALL)
            intro = html_unescape(intro_m.group(1).strip()) if intro_m else ""

            # 价格和状态
            price_m = re.search(r'product_price[^>]*>(.*?)</div>', block, re.DOTALL)
            price_str = ""
            price_num = 0.0
            status = "未知"

            if price_m:
                price_block = price_m.group(1)
                # 提取价格数字
                p = re.search(r'￥([\d.]+)', price_block)
                if p:
                    price_str = f"￥{p.group(1)}"
                    price_num = float(p.group(1))
                # 判断状态
                if "今日已满" in price_block:
                    status = "今日已满"
                elif "券码上传" in price_block:
                    status = "可上传"
                elif price_num == 0:
                    status = "其他"

            # 图片
            img_m = re.search(r'<img[^>]+src="([^"]+)"', block)
            image = img_m.group(1) if img_m else ""
            if image and not image.startswith("http"):
                image = BASE_URL + image

            products.append({
                "id": int(pid),
                "title": title,
                "intro": intro,
                "price": price_num,
                "price_str": price_str,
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


def find_latest_html():
    """找最新的已爬取HTML文件"""
    if not os.path.exists(FETCH_DIR):
        return None
    files = [f for f in os.listdir(FETCH_DIR) if f.endswith(".html")]
    if not files:
        return None
    # 按修改时间排序，取最新
    files.sort(key=lambda f: os.path.getmtime(os.path.join(FETCH_DIR, f)), reverse=True)
    return os.path.join(FETCH_DIR, files[0])


def export_to_excel(categories, output_path):
    """生成格式化的Excel报表"""
    wb = Workbook()

    # =============================================
    # 样式定义
    # =============================================
    # 颜色
    HEADER_FILL = PatternFill(start_color="2773CA", end_color="2773CA", fill_type="solid")
    HEADER_FONT = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
    CAT_FILL = PatternFill(start_color="E8F0FE", end_color="E8F0FE", fill_type="solid")
    CAT_FONT = Font(name="微软雅黑", size=11, bold=True, color="2773CA")
    DATA_FONT = Font(name="微软雅黑", size=10)
    PRICE_FONT = Font(name="微软雅黑", size=10, bold=True, color="CC0000")
    STATUS_FULL = Font(name="微软雅黑", size=10, color="999999")
    STATUS_OK = Font(name="微软雅黑", size=10, color="2773CA", bold=True)
    TITLE_FONT = Font(name="微软雅黑", size=16, bold=True, color="2773CA")
    SUBTITLE_FONT = Font(name="微软雅黑", size=10, color="666666")

    # 对齐
    CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
    LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
    RIGHT = Alignment(horizontal="right", vertical="center")

    # 边框
    THIN_BORDER = Border(
        left=Side(style="thin", color="D0D0D0"),
        right=Side(style="thin", color="D0D0D0"),
        top=Side(style="thin", color="D0D0D0"),
        bottom=Side(style="thin", color="D0D0D0"),
    )

    ALT_ROW_FILL = PatternFill(start_color="F8F9FA", end_color="F8F9FA", fill_type="solid")

    # =============================================
    # Sheet 1: 商品总览（按分类整理）
    # =============================================
    ws1 = wb.active
    ws1.title = "商品总览"

    # 标题行
    ws1.merge_cells("A1:G1")
    ws1["A1"] = "贝贝票 · 商品数据总览"
    ws1["A1"].font = TITLE_FONT
    ws1["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[1].height = 36

    ws1.merge_cells("A2:G2")
    ws1["A2"] = f"数据来源: beibeipiao.91kaquan.com  |  导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  |  共 {sum(len(c['products']) for c in categories)} 个商品"
    ws1["A2"].font = SUBTITLE_FONT
    ws1["A2"].alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[2].height = 22

    # 表头
    headers = ["序号", "分类", "商品名称", "回收价格", "状态", "备注说明", "商品ID"]
    col_widths = [6, 14, 42, 12, 12, 38, 10]

    row = 4
    for ci, (h, w) in enumerate(zip(headers, col_widths), 1):
        cell = ws1.cell(row=row, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = CENTER
        cell.border = THIN_BORDER
        ws1.column_dimensions[get_column_letter(ci)].width = w

    row = 5
    seq = 0
    for cat in categories:
        for pi, prod in enumerate(cat["products"]):
            seq += 1
            is_alt = seq % 2 == 0

            # 序号
            ws1.cell(row=row, column=1, value=seq).font = DATA_FONT
            ws1.cell(row=row, column=1).alignment = CENTER

            # 分类
            ws1.cell(row=row, column=2, value=cat["name"]).font = DATA_FONT
            ws1.cell(row=row, column=2).alignment = CENTER

            # 商品名称
            ws1.cell(row=row, column=3, value=prod["title"]).font = DATA_FONT
            ws1.cell(row=row, column=3).alignment = LEFT

            # 价格
            ws1.cell(row=row, column=4, value=prod["price"]).font = PRICE_FONT
            ws1.cell(row=row, column=4).alignment = RIGHT
            ws1.cell(row=row, column=4).number_format = '￥#,##0.00'

            # 状态
            status_cell = ws1.cell(row=row, column=5, value=prod["status"])
            status_cell.alignment = CENTER
            status_cell.font = STATUS_FULL if prod["status"] == "今日已满" else STATUS_OK

            # 备注
            ws1.cell(row=row, column=6, value=prod["intro"]).font = DATA_FONT
            ws1.cell(row=row, column=6).alignment = LEFT

            # 商品ID
            ws1.cell(row=row, column=7, value=prod["id"]).font = DATA_FONT
            ws1.cell(row=row, column=7).alignment = CENTER

            # 行样式
            for ci in range(1, 8):
                ws1.cell(row=row, column=ci).border = THIN_BORDER
                if is_alt:
                    ws1.cell(row=row, column=ci).fill = ALT_ROW_FILL

            ws1.row_dimensions[row].height = 22
            row += 1

    # 冻结表头
    ws1.freeze_panes = "A5"
    # 自动筛选
    ws1.auto_filter.ref = f"A4:G{row - 1}"

    # =============================================
    # Sheet 2: 分类汇总
    # =============================================
    ws2 = wb.create_sheet("分类汇总")

    ws2.merge_cells("A1:F1")
    ws2["A1"] = "分类统计汇总"
    ws2["A1"].font = TITLE_FONT
    ws2["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws2.row_dimensions[1].height = 36

    # 表头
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
    total_prods = 0
    total_ok = 0
    total_full = 0
    total_other = 0
    total_price = 0.0
    total_price_count = 0

    for cat in sorted(categories, key=lambda c: len(c["products"]), reverse=True):
        prods = cat["products"]
        n_ok = sum(1 for p in prods if p["status"] == "可上传")
        n_full = sum(1 for p in prods if p["status"] == "今日已满")
        n_other = sum(1 for p in prods if p["status"] not in ("可上传", "今日已满"))
        prices = [p["price"] for p in prods if p["price"] > 0]
        avg_price = sum(prices) / len(prices) if prices else 0

        total_prods += len(prods)
        total_ok += n_ok
        total_full += n_full
        total_other += n_other
        total_price += sum(prices)
        total_price_count += len(prices)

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

    # 合计行
    row += 1
    ws2.cell(row=row, column=1, value="合计").font = Font(name="微软雅黑", size=10, bold=True)
    ws2.cell(row=row, column=2, value=total_prods).font = Font(name="微软雅黑", size=10, bold=True)
    ws2.cell(row=row, column=3, value=total_ok).font = Font(name="微软雅黑", size=10, bold=True, color="2773CA")
    ws2.cell(row=row, column=4, value=total_full).font = Font(name="微软雅黑", size=10, bold=True, color="CC0000")
    ws2.cell(row=row, column=5, value=total_other).font = Font(name="微软雅黑", size=10, bold=True)
    avg_all = total_price / total_price_count if total_price_count else 0
    ws2.cell(row=row, column=6, value=avg_all).font = Font(name="微软雅黑", size=10, bold=True, color="CC0000")
    ws2.cell(row=row, column=6).number_format = '￥#,##0.00'
    for ci in range(1, 7):
        ws2.cell(row=row, column=ci).alignment = CENTER
        ws2.cell(row=row, column=ci).border = THIN_BORDER

    ws2.freeze_panes = "A4"

    # =============================================
    # Sheet 3: 可上传商品（筛选可用的）
    # =============================================
    ws3 = wb.create_sheet("可上传商品")

    ws3.merge_cells("A1:E1")
    ws3["A1"] = "可上传商品列表"
    ws3["A1"].font = TITLE_FONT
    ws3["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws3.row_dimensions[1].height = 36

    ok_headers = ["序号", "分类", "商品名称", "回收价格", "备注说明"]
    ok_widths = [6, 14, 42, 12, 40]

    for ci, (h, w) in enumerate(zip(ok_headers, ok_widths), 1):
        cell = ws3.cell(row=3, column=ci, value=h)
        cell.font = HEADER_FONT
        cell.fill = PatternFill(start_color="2E7D32", end_color="2E7D32", fill_type="solid")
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

    # 保存
    wb.save(output_path)
    return output_path


def main():
    # 找最新HTML
    html_path = find_latest_html()
    if not html_path:
        print("  [✗] 未找到已爬取的HTML文件，请先运行爬虫")
        return False

    print(f"  [·] 读取数据: {os.path.basename(html_path)}")

    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()

    # 解析
    categories = parse_products(html)
    total = sum(len(c["products"]) for c in categories)
    print(f"  [✓] 解析完成: {len(categories)} 个分类, {total} 个商品")

    # 导出
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"贝贝票商品数据_{ts}.xlsx"
    output_path = os.path.join(DESKTOP, filename)

    export_to_excel(categories, output_path)
    print(f"  [✓] Excel已保存: {output_path}")
    print(f"       Sheet 1: 商品总览 ({total}条)")
    print(f"       Sheet 2: 分类汇总 ({len(categories)}类)")
    print(f"       Sheet 3: 可上传商品")

    return True


if __name__ == "__main__":
    main()
