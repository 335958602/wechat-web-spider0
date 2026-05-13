"""
精准操控微信PC端 - 自动打开链接获取Cookie
===========================================
基于探测结果:
  - 窗口类名: Qt51514QWindowIcon
  - 窗口名: 微信
  - 位置: (82,55), 大小: 896x648
"""

import os
import sys
import time
import shutil
import sqlite3
import tempfile
import subprocess

BASE_URL = "https://beibeipiao.91kaquan.com"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
COOKIE_FILE = os.path.join(SCRIPT_DIR, "spider_output", "latest_cookie.txt")
CAPTURE_FILE = os.path.join(SCRIPT_DIR, "spider_output", "auto_data", "mitmproxy_cookies.txt")


def find_wechat_window():
    """精确找到微信主窗口"""
    import pygetwindow as gw

    # 优先找 Qt 窗口（主窗口）
    wins = gw.getWindowsWithTitle('微信')
    if not wins:
        print("[!] 未找到微信窗口")
        return None

    # 找最大的那个（主窗口通常更大）
    main_win = max(wins, key=lambda w: w.width * w.height)
    return main_win


def send_url_to_filehelper(win):
    """在微信中发送URL给文件传输助手"""
    import pyautogui
    import pyperclip

    # 激活窗口
    try:
        win.activate()
    except Exception:
        pass
    time.sleep(0.5)

    wx = win.left
    wy = win.top
    ww = win.width
    wh = win.height

    print(f"[*] 微信窗口: ({wx},{wy}) {ww}x{wh}")

    # === Step 1: 打开搜索框 (Ctrl+F) ===
    print("[*] Ctrl+F 打开搜索...")
    pyautogui.hotkey('ctrl', 'f')
    time.sleep(1.5)

    # === Step 2: 输入"文件传输助手"搜索 ===
    print("[*] 搜索'文件传输助手'...")
    pyperclip.copy('文件传输助手')
    pyautogui.hotkey('ctrl', 'a')  # 先全选清空
    time.sleep(0.2)
    pyautogui.hotkey('ctrl', 'v')  # 粘贴
    time.sleep(2)

    # === Step 3: 按回车选中搜索结果 ===
    pyautogui.press('enter')
    time.sleep(1.5)

    # === Step 4: 点击消息输入框 ===
    # 输入框在窗口底部中间区域
    input_x = wx + ww // 2
    input_y = wy + wh - 70
    print(f"[*] 点击输入框 ({input_x}, {input_y})...")
    pyautogui.click(input_x, input_y)
    time.sleep(0.5)

    # === Step 5: 输入URL ===
    print(f"[*] 输入URL: {BASE_URL}")
    pyperclip.copy(BASE_URL)
    pyautogui.hotkey('ctrl', 'v')
    time.sleep(0.5)

    # === Step 6: 发送 ===
    pyautogui.press('enter')
    print("[✓] URL已发送!")
    time.sleep(2)

    # === Step 7: 点击刚发送的链接 ===
    # 自己发的消息在聊天区域右侧
    # 链接应该在输入框上方约100-150px的位置
    link_x = wx + ww // 2 + 80   # 自己发的消息偏右
    link_y = wy + wh - 200

    print(f"[*] 点击链接 ({link_x}, {link_y})...")
    pyautogui.moveTo(link_x, link_y)
    time.sleep(0.3)
    pyautogui.doubleClick(link_x, link_y)
    time.sleep(1)

    print("[✓] 已尝试点击链接")


def click_link_in_chat(win):
    """尝试在聊天区域中找到并点击链接"""
    import pyautogui

    wx = win.left
    wy = win.top
    ww = win.width
    wh = win.height

    # 聊天消息区域：从底部往上扫描，找蓝色链接
    # 自己发的消息在右侧，大约在 x=ww//2 到 x=ww-100 的范围
    # y方向从 wh-250 到 wh-100

    center_x = wx + int(ww * 0.65)  # 偏右
    center_y = wy + wh - 180

    print(f"[*] 尝试点击链接区域 ({center_x}, {center_y})")

    # 方法1: 双击
    pyautogui.moveTo(center_x, center_y)
    time.sleep(0.2)
    pyautogui.doubleClick(center_x, center_y)
    time.sleep(2)

    # 方法2: 如果微信弹出了内嵌浏览器窗口，检查
    import pygetwindow as gw
    time.sleep(1)
    for w in gw.getWindowsWithTitle(''):
        pass  # 微信内嵌浏览器可能没有独立标题

    # 检查是否已经有新窗口弹出
    all_wins = gw.getAllWindows()
    for w in all_wins:
        if 'beibeipiao' in w.title.lower() or '91kaquan' in w.title.lower():
            print(f"[✓] 检测到目标网页窗口: {w.title}")
            return True

    print("[*] 未检测到独立窗口，链接可能在微信内嵌浏览器中打开了")
    return False


def start_mitmproxy():
    """启动mitmproxy"""
    mitmdump = os.path.join(
        os.environ.get("USERPROFILE", ""),
        "AppData", "Roaming", "Python", "Python312", "Scripts", "mitmdump.exe"
    )

    addon_code = f'''
import os
TARGET = "beibeipiao.91kaquan.com"
OUTPUT = r"{CAPTURE_FILE}"

class S:
    def request(self, flow):
        if TARGET in flow.request.pretty_host:
            c = flow.request.headers.get("Cookie", "")
            if c:
                with open(OUTPUT, "w", encoding="utf-8") as f:
                    f.write(c)
                print(f"[COOKIE] {{len(c)}} chars")
    def response(self, flow):
        if TARGET in flow.request.pretty_host:
            cs = flow.response.headers.get_all("Set-Cookie")
            if cs:
                parts = [c.split(";")[0].strip() for c in cs]
                e = open(OUTPUT, "r").read().strip() if os.path.exists(OUTPUT) else ""
                r = (e + "; " + "; ".join(parts)) if e else "; ".join(parts)
                with open(OUTPUT, "w") as f:
                    f.write(r)

addons = [S()]
'''
    os.makedirs(os.path.dirname(CAPTURE_FILE), exist_ok=True)
    addon_path = os.path.join(SCRIPT_DIR, "spider_output", "_sniffer.py")
    with open(addon_path, "w", encoding="utf-8") as f:
        f.write(addon_code)

    if os.path.exists(CAPTURE_FILE):
        os.unlink(CAPTURE_FILE)

    port = 18080
    proc = subprocess.Popen(
        [mitmdump, "-s", addon_path, "-p", str(port), "--set", "block_global=false", "-q"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )

    import socket
    for _ in range(15):
        time.sleep(0.5)
        s = socket.socket()
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", port)) == 0:
            s.close()
            return proc, port
        s.close()

    return None, port


def set_proxy(on, port=18080):
    import winreg, ctypes
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Internet Settings", 0, winreg.KEY_SET_VALUE)
    if on:
        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, f"127.0.0.1:{port}")
    else:
        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
    winreg.CloseKey(key)
    ctypes.windll.wininet.InternetSetOptionW(0, 39, 0, 0)
    ctypes.windll.wininet.InternetSetOptionW(0, 37, 0, 0)


def check_local_cookie():
    """检查本地Cookie数据库"""
    cookie_db = os.path.join(
        os.environ.get("USERPROFILE", ""),
        "AppData", "Roaming", "Tencent", "xwechat",
        "radium", "web", "profiles",
        "webview_07aec4e92062fe7031f9dd2e72a9bd3d",
        "Network", "Cookies"
    )
    if not os.path.exists(cookie_db):
        return None

    try:
        tmp = os.path.join(tempfile.gettempdir(), "cookies_tmp_db")
        shutil.copy2(cookie_db, tmp)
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


def wait_cookie(timeout=120):
    print(f"[*] 等待Cookie (最多 {timeout}秒)...")
    start = time.time()
    while time.time() - start < timeout:
        # 先检查mitmproxy抓到的
        if os.path.exists(CAPTURE_FILE):
            with open(CAPTURE_FILE, "r", encoding="utf-8") as f:
                c = f.read().strip()
            if c and len(c) > 10:
                return c

        # 也检查本地数据库（微信可能已经保存了Cookie）
        local = check_local_cookie()
        if local and len(local) > 10:
            return local

        time.sleep(1)

    return None


def main():
    print("╔══════════════════════════════════════════════════╗")
    print("║   微信自动授权获取Cookie                         ║")
    print("╚══════════════════════════════════════════════════╝\n")

    # 0. 先检查本地
    print("[Step 0] 检查本地Cookie数据库...")
    local = check_local_cookie()
    if local:
        print(f"[✓] 本地已有Cookie ({len(local)} 字符)")
        os.makedirs(os.path.dirname(COOKIE_FILE), exist_ok=True)
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            f.write(local)
        print(f"[*] 已保存到: {COOKIE_FILE}")
        return local

    print("[*] 本地无Cookie，启动自动授权流程\n")

    # 1. 找微信窗口
    print("[Step 1] 查找微信窗口...")
    win = find_wechat_window()
    if not win:
        print("[!] 找不到微信窗口，请先打开微信")
        return None

    print(f"[✓] 微信窗口: ({win.left},{win.top}) {win.width}x{win.height}")

    # 2. 启动mitmproxy
    print("\n[Step 2] 启动mitmproxy抓包...")
    mitm_proc, mitm_port = start_mitmproxy()
    if not mitm_proc:
        print("[!] mitmproxy启动失败")
        return None

    # 3. 设置系统代理
    print("\n[Step 3] 开启系统代理...")
    set_proxy(True, mitm_port)
    time.sleep(1)

    try:
        # 4. 操控微信发送链接并点击
        print("\n[Step 4] 自动操控微信...")
        send_url_to_filehelper(win)
        time.sleep(2)

        # 5. 等待Cookie
        print("\n[Step 5] 等待微信授权完成...")
        cookie = wait_cookie(timeout=120)

        if cookie:
            os.makedirs(os.path.dirname(COOKIE_FILE), exist_ok=True)
            with open(COOKIE_FILE, "w", encoding="utf-8") as f:
                f.write(cookie)
            print(f"\n{'='*50}")
            print(f"  ✅ Cookie获取成功! ({len(cookie)} 字符)")
            print(f"  保存位置: {COOKIE_FILE}")
            print(f"{'='*50}")
            return cookie
        else:
            print("\n[!] 未能自动获取Cookie")
            print("    可能原因:")
            print("    1. 微信未自动打开链接")
            print("    2. 微信弹出授权页面后未自动确认")
            print("    3. mitmproxy未成功拦截请求")
            print("\n    请手动在微信中打开链接后重新运行")

    finally:
        set_proxy(False)
        if mitm_proc and mitm_proc.poll() is None:
            mitm_proc.terminate()
        print("[*] 已清理代理和抓包进程")

    return None


if __name__ == "__main__":
    result = main()
    if result:
        print(f"\nCookie预览: {result[:120]}...")
    else:
        print("\n[!] Cookie获取失败")
        sys.exit(1)
