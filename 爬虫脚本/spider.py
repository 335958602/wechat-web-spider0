"""
全自动零干预爬虫 - beibeipiao.91kaquan.com
===========================================
爬取失败 → 自动检测Cookie过期 → 自动操控微信刷新 → 重新爬取
全程无需人工操作

使用:
  python spider.py                      # 一键爬取首页
  python spider.py --pages /,/UserCenter/Index   # 爬多个页面
  python spider.py --daemon --interval 300       # 后台守护，自动刷新
"""

import os
import re
import sys
import json
import time
import shutil
import sqlite3
import tempfile
import subprocess
import argparse
from datetime import datetime

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ============================================================
# 配置
# ============================================================
BASE_URL = "https://beibeipiao.91kaquan.com"
TARGET_DOMAIN = "beibeipiao.91kaquan.com"
WECHAT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36 "
    "MicroMessenger/7.0.20.1781"
)
PROXY_PORT = 18080

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(SCRIPT_DIR, "spider_output")
COOKIE_FILE = os.path.join(DATA_DIR, "cookie.txt")
CAPTURE_FILE = os.path.join(DATA_DIR, "_mitm_cookies.txt")
FETCH_DIR = os.path.join(DATA_DIR, "pages")

WECHAT_USER_HASH = "07aec4e92062fe7031f9dd2e72a9bd3d"
WECHAT_COOKIE_DB = os.path.join(
    os.environ.get("USERPROFILE", ""),
    "AppData", "Roaming", "Tencent", "xwechat",
    "radium", "web", "profiles",
    f"webview_{WECHAT_USER_HASH}",
    "Network", "Cookies"
)
MITMDUMP = os.path.join(
    os.environ.get("USERPROFILE", ""),
    "AppData", "Roaming", "Python", "Python312", "Scripts", "mitmdump.exe"
)

# 全局状态
_current_cookie = ""
_mitm_proc = None
_max_cookie_refresh = 3  # 单次运行最多刷新Cookie次数


def log(msg, level="info"):
    """统一日志"""
    ts = datetime.now().strftime("%H:%M:%S")
    icons = {"ok": "✓", "err": "✗", "warn": "!", "info": "·", "cookie": "🍪"}
    icon = icons.get(level, "·")
    print(f"  [{ts}] [{icon}] {msg}")


# ============================================================
# Cookie 管理（读取 / 验证 / 刷新）
# ============================================================

def load_cookie():
    """从文件加载Cookie"""
    global _current_cookie
    if os.path.exists(COOKIE_FILE):
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            c = f.read().strip()
        if c:
            _current_cookie = c
            log(f"从文件加载Cookie ({len(c)} 字符)")
            return True
    return False


def save_cookie(cookie_str):
    """保存Cookie到文件"""
    global _current_cookie
    _current_cookie = cookie_str
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(COOKIE_FILE, "w", encoding="utf-8") as f:
        f.write(cookie_str)
    log(f"Cookie已保存 ({len(cookie_str)} 字符)", "cookie")


def read_local_cookie_db():
    """从微信Chromium本地数据库读取Cookie"""
    if not os.path.exists(WECHAT_COOKIE_DB):
        return None
    try:
        tmp = os.path.join(tempfile.gettempdir(), "_wx_cookies_tmp")
        shutil.copy2(WECHAT_COOKIE_DB, tmp)
        conn = sqlite3.connect(tmp)
        cur = conn.cursor()
        cur.execute("SELECT name, value FROM cookies WHERE host_key LIKE '%91kaquan%'")
        rows = cur.fetchall()
        conn.close()
        os.unlink(tmp)
        if rows:
            return "; ".join(f"{r[0]}={r[1]}" for r in rows)
    except Exception:
        pass
    return None


def test_cookie(cookie_str=None):
    """
    测试Cookie是否有效，返回 (有效, 状态描述)
    有效 = 能正常访问首页且不被重定向到微信OAuth
    """
    c = cookie_str or _current_cookie
    if not c:
        return False, "无Cookie"

    try:
        s = requests.Session()
        s.headers.update({"User-Agent": WECHAT_UA, "Cookie": c})
        r = s.get(BASE_URL, timeout=12, allow_redirects=False)

        if r.status_code == 200:
            # 还要检查内容是否是登录后的页面
            if "首页" in r.text or "产品" in r.text or len(r.text) > 5000:
                return True, f"有效 (HTTP 200, {len(r.text)} chars)"
            elif "open.weixin.qq.com" in r.text:
                return False, "页面包含微信授权链接"
            else:
                return True, f"可能有效 (HTTP 200, {len(r.text)} chars)"

        elif r.status_code in (301, 302):
            loc = r.headers.get("Location", "")
            if "open.weixin.qq.com" in loc:
                return False, "已过期 (重定向到微信OAuth)"
            elif "/Account/Login" in loc:
                return False, "已过期 (重定向到登录)"
            else:
                return True, f"可能有效 (302 → {loc[:60]})"

        else:
            return False, f"异常 (HTTP {r.status_code})"
    except Exception as e:
        return False, f"请求失败: {e}"


def ensure_cookie(refresh_count=0):
    """
    确保有有效Cookie。优先级：
    1. 当前内存中的Cookie
    2. 本地Cookie文件
    3. 微信Chromium数据库
    4. 自动操控微信刷新
    """
    if refresh_count >= _max_cookie_refresh:
        log("Cookie刷新次数已达上限，放弃", "err")
        return False

    # 1. 内存
    if _current_cookie:
        ok, desc = test_cookie()
        if ok:
            log(f"当前Cookie: {desc}", "ok")
            return True

    # 2. 文件
    if load_cookie():
        ok, desc = test_cookie()
        if ok:
            log(f"文件Cookie: {desc}", "ok")
            return True

    # 3. 微信本地数据库
    log("尝试从微信本地数据库读取Cookie...")
    local = read_local_cookie_db()
    if local:
        save_cookie(local)
        ok, desc = test_cookie()
        if ok:
            log(f"数据库Cookie: {desc}", "ok")
            return True

    # 4. 全自动刷新
    log("所有本地Cookie无效，启动自动刷新...", "warn")
    new_cookie = auto_refresh_cookie()
    if new_cookie:
        save_cookie(new_cookie)
        ok, desc = test_cookie(new_cookie)
        if ok:
            log(f"刷新后Cookie: {desc}", "ok")
            return True
        else:
            log(f"刷新后Cookie仍然无效: {desc}，重试...", "warn")
            return ensure_cookie(refresh_count + 1)

    return False


# ============================================================
# 自动刷新Cookie（操控微信 + mitmproxy抓包）
# ============================================================

def _start_mitmproxy():
    """启动mitmproxy代理"""
    global _mitm_proc

    addon_code = f'''
import os
T = "{TARGET_DOMAIN}"
O = r"{CAPTURE_FILE}"
class S:
    def request(self, flow):
        if T in flow.request.pretty_host:
            c = flow.request.headers.get("Cookie", "")
            if c:
                open(O, "w", encoding="utf-8").write(c)
    def response(self, flow):
        if T in flow.request.pretty_host:
            cs = flow.response.headers.get_all("Set-Cookie")
            if cs:
                ps = [c.split(";")[0].strip() for c in cs]
                e = open(O, "r").read().strip() if os.path.exists(O) else ""
                open(O, "w").write((e + "; " + "; ".join(ps)) if e else "; ".join(ps))
addons = [S()]
'''
    os.makedirs(DATA_DIR, exist_ok=True)
    addon_path = os.path.join(DATA_DIR, "_sniffer.py")
    with open(addon_path, "w", encoding="utf-8") as f:
        f.write(addon_code)

    if os.path.exists(CAPTURE_FILE):
        os.unlink(CAPTURE_FILE)

    _mitm_proc = subprocess.Popen(
        [MITMDUMP, "-s", addon_path, "-p", str(PROXY_PORT),
         "--set", "block_global=false", "-q"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )

    import socket
    for _ in range(15):
        time.sleep(0.5)
        s = socket.socket()
        s.settimeout(1)
        ok = s.connect_ex(("127.0.0.1", PROXY_PORT)) == 0
        s.close()
        if ok:
            return True
    return False


def _stop_mitmproxy():
    """停止mitmproxy"""
    global _mitm_proc
    if _mitm_proc and _mitm_proc.poll() is None:
        _mitm_proc.terminate()
        try:
            _mitm_proc.wait(timeout=5)
        except Exception:
            _mitm_proc.kill()
    _mitm_proc = None


def _set_proxy(on):
    """设置/关闭Windows系统代理"""
    import winreg, ctypes
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        0, winreg.KEY_SET_VALUE)
    if on:
        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, f"127.0.0.1:{PROXY_PORT}")
    else:
        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
    winreg.CloseKey(key)
    ctypes.windll.wininet.InternetSetOptionW(0, 39, 0, 0)
    ctypes.windll.wininet.InternetSetOptionW(0, 37, 0, 0)


def _control_wechat():
    """自动操控微信: 搜索文件传输助手 → 发URL → 点击打开"""
    import pygetwindow as gw
    import pyautogui
    import pyperclip

    # 找微信窗口
    wins = gw.getWindowsWithTitle('微信')
    if not wins:
        log("未找到微信窗口", "err")
        return False
    win = max(wins, key=lambda w: w.width * w.height)

    # 激活
    try:
        win.activate()
    except Exception:
        pass
    time.sleep(0.5)

    wx, wy, ww, wh = win.left, win.top, win.width, win.height

    # Ctrl+F 搜索
    pyautogui.hotkey('ctrl', 'f')
    time.sleep(1.5)

    # 粘贴"文件传输助手"
    pyperclip.copy('文件传输助手')
    pyautogui.hotkey('ctrl', 'a')
    time.sleep(0.2)
    pyautogui.hotkey('ctrl', 'v')
    time.sleep(2)

    # 回车选中
    pyautogui.press('enter')
    time.sleep(1.5)

    # 点击输入框
    pyautogui.click(wx + ww // 2, wy + wh - 70)
    time.sleep(0.5)

    # 粘贴URL
    pyperclip.copy(BASE_URL)
    pyautogui.hotkey('ctrl', 'v')
    time.sleep(0.5)

    # 发送
    pyautogui.press('enter')
    time.sleep(2)

    # 点击链接
    pyautogui.doubleClick(wx + ww // 2 + 80, wy + wh - 200)
    time.sleep(1)

    return True


def auto_refresh_cookie():
    """
    完整的自动刷新流程:
    启动mitmproxy → 设置代理 → 操控微信打开链接 → 等待Cookie → 清理
    """
    log("启动Cookie自动刷新...")

    if not _start_mitmproxy():
        log("mitmproxy启动失败", "err")
        return None

    _set_proxy(True)
    time.sleep(1)

    try:
        _control_wechat()

        # 等待Cookie
        log("等待Cookie捕获 (最多120秒)...")
        for i in range(120):
            # 检查mitmproxy抓到的
            if os.path.exists(CAPTURE_FILE):
                with open(CAPTURE_FILE, "r", encoding="utf-8") as f:
                    c = f.read().strip()
                if c and len(c) > 10:
                    log(f"mitmproxy捕获到Cookie!", "ok")
                    return c

            # 也检查本地数据库
            local = read_local_cookie_db()
            if local and len(local) > 10:
                log("从本地数据库获取到Cookie!", "ok")
                return local

            time.sleep(1)

        log("等待Cookie超时", "err")
        return None

    finally:
        _set_proxy(False)
        _stop_mitmproxy()
        log("已清理代理和抓包进程")


# ============================================================
# 爬虫核心
# ============================================================

def create_session():
    """创建带Cookie的HTTP会话"""
    s = requests.Session()
    s.headers.update({
        "User-Agent": WECHAT_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Cookie": _current_cookie,
        "Referer": BASE_URL + "/",
    })
    retry = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
    s.mount("https://", HTTPAdapter(max_retries=retry))
    return s


def fetch_page(path, session=None, auto_retry=True):
    """
    爬取单个页面。
    如果返回Cookie过期信号，自动刷新Cookie后重试。
    返回 (内容, 是否成功)
    """
    url = BASE_URL + path
    s = session or create_session()

    try:
        resp = s.get(url, timeout=20, allow_redirects=True)

        # === 检测Cookie过期 ===
        if _is_cookie_expired(resp):
            if auto_retry:
                log(f"爬取 {path} 时Cookie过期，自动刷新...", "warn")
                if ensure_cookie():
                    return fetch_page(path, auto_retry=False)  # 用新Cookie重试一次
                else:
                    log("Cookie刷新失败", "err")
                    return None, False
            else:
                log(f"重试后 {path} 仍然Cookie过期", "err")
                return None, False

        if resp.status_code == 200 and len(resp.text) > 100:
            # 保存
            os.makedirs(FETCH_DIR, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe = re.sub(r'[^\w]', '_', path.strip('/')) or "index"
            fp = os.path.join(FETCH_DIR, f"{safe}_{ts}.html")
            with open(fp, "w", encoding="utf-8") as f:
                f.write(resp.text)

            # 简要分析
            title = re.search(r"<title>(.*?)</title>", resp.text, re.IGNORECASE)
            title_text = title.group(1) if title else "(无标题)"
            log(f"{path} → {title_text} ({len(resp.text)} chars)", "ok")

            return resp.text, True
        else:
            log(f"{path} → HTTP {resp.status_code} ({len(resp.text)} chars)", "warn")
            return resp.text if resp.text else None, False

    except Exception as e:
        log(f"{path} → 请求异常: {e}", "err")
        return None, False


def _is_cookie_expired(resp):
    """判断响应是否意味着Cookie已过期"""
    # 1. 重定向到微信OAuth
    if "open.weixin.qq.com" in resp.url:
        return True
    # 2. 重定向到登录页
    if "/Account/Login" in resp.url and "code=" not in resp.url:
        return True
    # 3. 页面内容包含OAuth相关提示
    if resp.status_code == 200:
        text = resp.text
        # 登录页面通常很短且包含特定关键词
        if len(text) < 2000 and ("登录" in text or "授权" in text or "微信" in text):
            if "首页" not in text and "产品" not in text:
                return True
    return False


# ============================================================
# 主程序
# ============================================================

def run_once(pages):
    """一次性爬取所有页面"""
    results = []
    for path in pages:
        content, ok = fetch_page(path)
        results.append({"path": path, "success": ok, "size": len(content) if content else 0})
        time.sleep(1)
    return results


def run_daemon(pages, interval):
    """守护模式：定时爬取 + Cookie自动刷新"""
    log(f"守护模式启动 (间隔 {interval}秒, 目标 {pages})")
    cycle = 0
    while True:
        cycle += 1
        log(f"--- 第 {cycle} 轮 ---")

        # 确保Cookie有效（无效则自动刷新）
        if not ensure_cookie():
            log("无法获取有效Cookie，等待重试...", "err")
            time.sleep(min(interval, 60))
            continue

        results = run_once(pages)
        ok_count = sum(1 for r in results if r["success"])
        log(f"本轮结果: {ok_count}/{len(results)} 成功")

        log(f"下一轮在 {interval}秒 后 (Ctrl+C 停止)")
        try:
            time.sleep(interval)
        except KeyboardInterrupt:
            log("用户中断，退出守护模式")
            break


def main():
    parser = argparse.ArgumentParser(
        description="全自动爬虫 - Cookie过期自动刷新，零手动操作",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--pages", "-p", default="/",
                        help="要爬取的页面路径，逗号分隔 (默认: /)")
    parser.add_argument("--daemon", "-d", action="store_true",
                        help="守护模式，定时爬取+自动刷新Cookie")
    parser.add_argument("--interval", "-i", type=int, default=300,
                        help="守护模式间隔秒数 (默认: 300)")
    parser.add_argument("--status", "-s", action="store_true",
                        help="仅检查当前Cookie状态")

    args = parser.parse_args()

    print("╔══════════════════════════════════════════════╗")
    print("║   全自动爬虫 · 零手动操作                     ║")
    print("║   beibeipiao.91kaquan.com                    ║")
    print("╚══════════════════════════════════════════════╝\n")

    pages = [p.strip() for p in args.pages.split(",") if p.strip()]

    # 状态检查模式
    if args.status:
        ensure_cookie()
        ok, desc = test_cookie()
        log(f"Cookie状态: {desc}", "ok" if ok else "err")
        return

    # 确保Cookie有效
    log("检查Cookie...")
    if not ensure_cookie():
        log("无法获取有效Cookie，退出", "err")
        sys.exit(1)

    if args.daemon:
        run_daemon(pages, args.interval)
    else:
        log(f"开始爬取: {pages}")
        results = run_once(pages)
        print(f"\n{'='*40}")
        ok = sum(1 for r in results if r["success"])
        log(f"完成: {ok}/{len(results)} 成功")
        for r in results:
            icon = "✓" if r["success"] else "✗"
            print(f"  [{icon}] {r['path']} ({r['size']} chars)")
        print(f"  输出目录: {FETCH_DIR}")
        print(f"{'='*40}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("已停止")
    finally:
        _stop_mitmproxy()
        _set_proxy(False)
