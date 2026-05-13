"""
全自动一体化微信网页爬虫
========================
beibeipiao.91kaquan.com - Cookie自动获取 + 爬虫 + 过期自动刷新

核心流程：
  1. 自动从微信PC端Chromium Cookie数据库读取Cookie
  2. 如果Cookie不存在/过期 → 启动mitmproxy代理
  3. 自动在微信中打开目标URL触发授权获取新Cookie
  4. 用新Cookie爬取页面
  5. 定时检测Cookie有效性，过期自动刷新

使用方法：
  python auto_spider.py                    # 一键运行
  python auto_spider.py --daemon           # 后台守护模式（自动刷新Cookie）
  python auto_spider.py --target /Order/List  # 爬取指定页面
  python auto_spider.py --interval 300     # 守护模式刷新间隔(秒)
"""

import argparse
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ============================================================
# 配置
# ============================================================

BASE_URL = "https://beibeipiao.91kaquan.com"
TARGET_DOMAIN = "beibeipiao.91kaquan.com"

# 微信Chromium内嵌浏览器的Cookie数据库路径
WECHAT_USER_HASH = "07aec4e92062fe7031f9dd2e72a9bd3d"
WECHAT_PROFILE_DIR = os.path.join(
    os.environ.get("USERPROFILE", ""),
    "AppData", "Roaming", "Tencent", "xwechat",
    "radium", "web", "profiles",
    f"webview_{WECHAT_USER_HASH}"
)
WECHAT_COOKIE_DB = os.path.join(WECHAT_PROFILE_DIR, "Network", "Cookies")

# mitmproxy路径
MITMDUMP_PATH = os.path.join(
    os.environ.get("USERPROFILE", ""),
    "AppData", "Roaming", "Python", "Python312", "Scripts", "mitmdump.exe"
)

# 微信可执行文件
WECHAT_EXE = r"C:\Program Files\Tencent\Weixin\Weixin.exe"

# 微信UA
WECHAT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36 "
    "MicroMessenger/7.0.20.1781"
)

# 输出目录
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "spider_output", "auto_data")
COOKIE_FILE = os.path.join(SCRIPT_DIR, "spider_output", "latest_cookie.txt")


# ============================================================
# Cookie读取模块 - 从微信Chromium数据库直接读取
# ============================================================

class CookieManager:
    """Cookie管理器 - 从微信本地数据库读取Cookie"""

    def __init__(self):
        self.cookie_string = ""
        self.cookie_dict = {}
        self.cookie_expire_time = None
        os.makedirs(OUTPUT_DIR, exist_ok=True)

    def read_from_chromium_db(self):
        """
        从微信WeChatAppEx的Chromium Cookie数据库读取Cookie
        因为微信运行时可能锁定数据库，所以先复制一份再读取
        """
        if not os.path.exists(WECHAT_COOKIE_DB):
            print(f"[!] Cookie数据库不存在: {WECHAT_COOKIE_DB}")
            return False

        try:
            # 复制到临时文件避免锁冲突
            tmp = os.path.join(tempfile.gettempdir(), "wechat_cookies_copy")
            shutil.copy2(WECHAT_COOKIE_DB, tmp)

            conn = sqlite3.connect(tmp)
            cursor = conn.cursor()

            # 查询目标域名的所有Cookie
            cursor.execute("""
                SELECT host_key, name, value, path, expires_utc, is_secure, is_httponly
                FROM cookies
                WHERE host_key LIKE ?
                ORDER BY host_key, path, name
            """, (f"%{TARGET_DOMAIN}%",))

            rows = cursor.fetchall()
            conn.close()
            os.unlink(tmp)

            if not rows:
                print(f"[*] Cookie数据库中没有 {TARGET_DOMAIN} 的Cookie")
                print("    需要先在微信中打开目标网页完成授权")
                return False

            # 解析Cookie
            cookies = {}
            for row in rows:
                host_key, name, value, path, expires_utc, is_secure, is_httponly = row
                cookies[name] = value

            if not cookies:
                return False

            self.cookie_dict = cookies
            self.cookie_string = "; ".join(f"{k}={v}" for k, v in cookies.items())

            # 检查过期时间
            earliest_expire = None
            for row in rows:
                exp = row[4]
                if exp and exp > 0:
                    # Chromium的expires_utc是微秒级的Webkit时间戳
                    # 转换: (expires_utc / 1000000) - 11644473600 = unix timestamp
                    try:
                        unix_ts = (exp / 1000000) - 11644473600
                        dt = datetime.fromtimestamp(unix_ts)
                        if earliest_expire is None or dt < earliest_expire:
                            earliest_expire = dt
                    except Exception:
                        pass

            self.cookie_expire_time = earliest_expire

            # 保存Cookie到文件
            with open(COOKIE_FILE, "w", encoding="utf-8") as f:
                f.write(self.cookie_string)

            print(f"[✓] 从Cookie数据库读取到 {len(cookies)} 个Cookie")
            print(f"    Cookie键: {', '.join(cookies.keys())}")
            if earliest_expire:
                remaining = earliest_expire - datetime.now()
                if remaining.total_seconds() > 0:
                    print(f"    最早过期时间: {earliest_expire} (剩余 {remaining})")
                else:
                    print(f"    ⚠️ Cookie已过期于: {earliest_expire}")
                    return False

            return True

        except Exception as e:
            print(f"[!] 读取Cookie数据库失败: {e}")
            return False

    def read_from_file(self):
        """从之前保存的Cookie文件读取"""
        if not os.path.exists(COOKIE_FILE):
            return False

        try:
            with open(COOKIE_FILE, "r", encoding="utf-8") as f:
                self.cookie_string = f.read().strip()

            if not self.cookie_string:
                return False

            # 解析
            for item in self.cookie_string.split(";"):
                item = item.strip()
                if "=" in item:
                    k, v = item.split("=", 1)
                    self.cookie_dict[k.strip()] = v.strip()

            print(f"[✓] 从文件读取到 {len(self.cookie_dict)} 个Cookie")
            return True

        except Exception:
            return False

    def is_valid(self):
        """检查Cookie是否有效（通过实际请求测试）"""
        if not self.cookie_string:
            return False

        session = self._create_session()
        try:
            resp = session.get(BASE_URL, timeout=15, allow_redirects=False)
            # 如果返回302且重定向到微信OAuth，说明Cookie无效
            if resp.status_code in (301, 302):
                location = resp.headers.get("Location", "")
                if "open.weixin.qq.com" in location:
                    print("[!] Cookie已失效 - 服务器重定向到微信授权")
                    return False
            # 200 或其他302（非微信授权）说明Cookie还有效
            if resp.status_code == 200:
                print("[✓] Cookie有效!")
                return True
            return True
        except Exception as e:
            print(f"[!] Cookie验证异常: {e}")
            return False

    def _create_session(self):
        """创建带微信UA和Cookie的requests会话"""
        session = requests.Session()
        session.headers.update({
            "User-Agent": WECHAT_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Cookie": self.cookie_string,
            "Referer": BASE_URL + "/",
        })

        retry = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        return session

    @property
    def session(self):
        return self._create_session()


# ============================================================
# Cookie自动刷新模块 - 通过mitmproxy抓包获取新Cookie
# ============================================================

class CookieRefresher:
    """Cookie自动刷新器 - 当Cookie过期时自动获取新Cookie"""

    def __init__(self, cookie_manager: CookieManager):
        self.cookie_manager = cookie_manager
        self.mitmdump_process = None
        self.proxy_port = 18080  # 使用非常用端口避免冲突
        self.capture_file = os.path.join(OUTPUT_DIR, "mitmproxy_cookies.txt")
        self._stop_event = threading.Event()

    def _write_capture_addon(self):
        """生成最小化的mitmproxy抓包addon，只抓Cookie"""
        addon_code = f'''
import os
TARGET = "{TARGET_DOMAIN}"
OUTPUT = r"{self.capture_file}"

class CookieSniffer:
    def request(self, flow):
        if TARGET in flow.request.pretty_host:
            cookie = flow.request.headers.get("Cookie", "")
            if cookie:
                with open(OUTPUT, "w", encoding="utf-8") as f:
                    f.write(cookie)
                print(f"[COOKIE] 捕获到Cookie: {{len(cookie)}} 字符")

    def response(self, flow):
        if TARGET in flow.request.pretty_host:
            # 也从Set-Cookie中提取
            cookies = flow.response.headers.get_all("Set-Cookie")
            if cookies:
                parts = []
                for c in cookies:
                    # 取分号前的 name=value 部分
                    parts.append(c.split(";")[0].strip())
                if parts:
                    existing = ""
                    if os.path.exists(OUTPUT):
                        with open(OUTPUT, "r") as f:
                            existing = f.read().strip()
                    combined = existing + "; " + "; ".join(parts) if existing else "; ".join(parts)
                    with open(OUTPUT, "w", encoding="utf-8") as f:
                        f.write(combined)

addons = [CookieSniffer()]
'''
        addon_path = os.path.join(OUTPUT_DIR, "_cookie_sniffer.py")
        with open(addon_path, "w", encoding="utf-8") as f:
            f.write(addon_code)
        return addon_path

    def start_mitmdump(self):
        """启动mitmdump代理"""
        addon_path = self._write_capture_addon()

        # 清除旧的捕获文件
        if os.path.exists(self.capture_file):
            os.unlink(self.capture_file)

        cmd = [
            MITMDUMP_PATH,
            "-s", addon_path,
            "-p", str(self.proxy_port),
            "--set", "block_global=false",
            "-q",  # 安静模式
        ]

        print(f"[*] 启动mitmproxy代理 (端口 {self.proxy_port})...")
        self.mitmdump_process = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

        # 等待端口就绪
        for _ in range(10):
            time.sleep(0.5)
            if self._is_port_listening(self.proxy_port):
                print(f"[✓] mitmproxy已就绪 (PID: {self.mitmdump_process.pid})")
                return True

        print("[!] mitmproxy启动超时")
        return False

    def stop_mitmdump(self):
        """停止mitmdump"""
        if self.mitmdump_process and self.mitmdump_process.poll() is None:
            self.mitmdump_process.terminate()
            try:
                self.mitmdump_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.mitmdump_process.kill()
            print("[*] mitmproxy已停止")

    def _is_port_listening(self, port):
        """检查端口是否在监听"""
        import socket
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1)
            result = s.connect_ex(("127.0.0.1", port))
            s.close()
            return result == 0
        except Exception:
            return False

    def set_system_proxy(self, enable=True):
        """设置/关闭Windows系统代理"""
        import winreg
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
                0, winreg.KEY_SET_VALUE
            )
            if enable:
                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
                winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, f"127.0.0.1:{self.proxy_port}")
            else:
                winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
            winreg.CloseKey(key)

            # 刷新IE代理设置使其立即生效
            self._refresh_proxy()
            return True
        except Exception as e:
            print(f"[!] 设置系统代理失败: {e}")
            return False

    def _refresh_proxy(self):
        """通知系统代理设置已更改"""
        try:
            import ctypes
            # InternetSetOption刷新代理
            internet_option_refresh = 37
            internet_option_settings_changed = 39
            wininet = ctypes.windll.wininet
            wininet.InternetSetOptionW(0, internet_option_settings_changed, 0, 0)
            wininet.InternetSetOptionW(0, internet_option_refresh, 0, 0)
        except Exception:
            pass

    def open_url_in_wechat(self, url):
        """通过Windows协议处理在微信中打开URL"""
        try:
            # 方法1: 通过微信的协议URL
            import subprocess
            # 使用Windows的start命令打开URL（会使用默认浏览器或关联程序）
            # 但我们需要让微信打开，所以直接用WeChatAppEx
            subprocess.Popen(
                ["cmd", "/c", "start", url],
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            print(f"[*] 已发送URL到系统默认程序: {url}")
            return True
        except Exception as e:
            print(f"[!] 打开URL失败: {e}")
            return False

    def wait_for_cookie(self, timeout=120):
        """等待Cookie被捕获"""
        print(f"[*] 等待Cookie捕获 (超时 {timeout}秒)...")
        print("    请在微信中打开目标网页并完成授权")

        start = time.time()
        while time.time() - start < timeout:
            if self._stop_event.is_set():
                return False

            if os.path.exists(self.capture_file):
                with open(self.capture_file, "r", encoding="utf-8") as f:
                    cookie_str = f.read().strip()
                if cookie_str and len(cookie_str) > 10:
                    # 成功获取到Cookie
                    self.cookie_manager.cookie_string = cookie_str
                    for item in cookie_str.split(";"):
                        item = item.strip()
                        if "=" in item:
                            k, v = item.split("=", 1)
                            self.cookie_manager.cookie_dict[k.strip()] = v.strip()

                    # 保存
                    with open(COOKIE_FILE, "w", encoding="utf-8") as f:
                        f.write(cookie_str)

                    print(f"[✓] 捕获到新Cookie! ({len(self.cookie_manager.cookie_dict)} 个键)")
                    return True

            time.sleep(1)

        print("[!] 等待Cookie超时")
        return False

    def refresh_cookie(self):
        """完整的Cookie刷新流程"""
        print("\n" + "=" * 50)
        print("  Cookie刷新流程启动")
        print("=" * 50)

        success = False
        try:
            # 1. 启动mitmproxy
            if not self.start_mitmdump():
                return False

            # 2. 设置系统代理
            self.set_system_proxy(True)
            time.sleep(1)

            # 3. 先尝试从本地数据库读取（可能在代理设置前就有新Cookie了）
            if self.cookie_manager.read_from_chromium_db():
                if self.cookie_manager.is_valid():
                    print("[✓] 本地数据库已有有效Cookie，无需重新授权")
                    success = True
                    return True

            # 4. 在微信中打开目标URL
            print("\n[*] 正在尝试自动打开微信中的网页...")
            self.open_url_in_wechat(BASE_URL)

            print("\n" + "-" * 50)
            print("  ⚠️  如果微信没有自动打开网页，请手动操作：")
            print("  1. 在微信中打开聊天（文件传输助手）")
            print("  2. 发送以下链接并点击打开：")
            print(f"     {BASE_URL}")
            print("  3. 完成微信授权登录")
            print("-" * 50)

            # 5. 等待Cookie
            if self.wait_for_cookie(timeout=180):
                success = True
                return True

            # 6. 最后再检查一次本地数据库
            if self.cookie_manager.read_from_chromium_db():
                success = True
                return True

        finally:
            # 清理
            self.set_system_proxy(False)
            self.stop_mitmdump()

        return success


# ============================================================
# 爬虫模块
# ============================================================

class WebSpider:
    """网页爬虫 - 使用有效Cookie爬取目标网站"""

    def __init__(self, cookie_manager: CookieManager):
        self.cm = cookie_manager

    def fetch_page(self, path="/", output_file=None):
        """爬取指定页面"""
        url = BASE_URL + path
        print(f"\n[*] 正在爬取: {url}")

        session = self.cm.session
        try:
            resp = session.get(url, timeout=20, allow_redirects=True)
            print(f"    状态码: {resp.status_code}")
            print(f"    最终URL: {resp.url}")
            print(f"    内容长度: {len(resp.text)} 字符")

            if "open.weixin.qq.com" in resp.url:
                print("[!] Cookie已失效，需要刷新")
                return None

            if resp.status_code == 200:
                # 保存
                if not output_file:
                    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                    safe_name = re.sub(r'[^\w]', '_', path.strip('/')) or "index"
                    output_file = os.path.join(OUTPUT_DIR, f"{safe_name}_{ts}.html")

                os.makedirs(os.path.dirname(output_file), exist_ok=True)
                with open(output_file, "w", encoding="utf-8") as f:
                    f.write(resp.text)
                print(f"[✓] 已保存: {output_file}")

                # 分析页面
                self._analyze_page(resp.text)
                return resp.text
            else:
                print(f"[!] 请求失败: HTTP {resp.status_code}")

        except Exception as e:
            print(f"[!] 请求异常: {e}")

        return None

    def fetch_api(self, api_path, method="GET", data=None, output_file=None):
        """请求API接口"""
        url = BASE_URL + api_path
        print(f"\n[*] API请求: {method} {url}")

        session = self.cm.session
        try:
            if method.upper() == "GET":
                resp = session.get(url, timeout=15)
            else:
                resp = session.post(url, json=data, timeout=15)

            print(f"    状态码: {resp.status_code}")

            if resp.status_code == 200:
                try:
                    json_data = resp.json()
                    if not output_file:
                        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                        output_file = os.path.join(OUTPUT_DIR, f"api_{ts}.json")

                    with open(output_file, "w", encoding="utf-8") as f:
                        json.dump(json_data, f, indent=2, ensure_ascii=False)
                    print(f"[✓] JSON已保存: {output_file}")
                    print(f"    数据: {json.dumps(json_data, ensure_ascii=False)[:200]}...")
                    return json_data
                except Exception:
                    # 不是JSON，保存为HTML
                    if not output_file:
                        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                        output_file = os.path.join(OUTPUT_DIR, f"response_{ts}.html")
                    with open(output_file, "w", encoding="utf-8") as f:
                        f.write(resp.text)
                    print(f"[✓] 响应已保存: {output_file}")
                    return resp.text
            else:
                print(f"[!] API请求失败: HTTP {resp.status_code}")

        except Exception as e:
            print(f"[!] API异常: {e}")

        return None

    def _analyze_page(self, html):
        """分析页面内容"""
        # 提取标题
        title_match = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE)
        if title_match:
            print(f"    页面标题: {title_match.group(1)}")

        # 提取链接
        links = re.findall(r'href=["\']([^"\']+)["\']', html)
        if links:
            unique_links = sorted(set(links))
            print(f"    发现 {len(unique_links)} 个链接")

        # 提取API接口
        api_patterns = [
            r'url:\s*["\']([^"\']+)["\']',
            r'\$\.(?:get|post|ajax)\(["\']([^"\']+)["\']',
            r'axios\.\w+\(["\']([^"\']+)["\']',
            r'fetch\(["\']([^"\']+)["\']',
            r'["\'](/(?:api|Ajax|Handler)/[^"\']+)["\']',
        ]
        apis = set()
        for pattern in api_patterns:
            apis.update(re.findall(pattern, html))

        if apis:
            print(f"    发现 {len(apis)} 个API端点:")
            for api in sorted(apis)[:20]:
                print(f"      - {api}")


# ============================================================
# 守护进程模式
# ============================================================

class Daemon:
    """守护进程 - 自动保持Cookie有效并定时爬取"""

    def __init__(self, cookie_manager, refresher, spider, interval=300):
        self.cm = cookie_manager
        self.refresher = refresher
        self.spider = spider
        self.interval = interval
        self._running = False

    def run(self, target_paths=None):
        """运行守护进程"""
        self._running = True
        if target_paths is None:
            target_paths = ["/"]

        print(f"\n{'='*50}")
        print(f"  守护进程模式")
        print(f"  刷新间隔: {self.interval}秒")
        print(f"  目标页面: {target_paths}")
        print(f"{'='*50}\n")

        cycle = 0
        while self._running:
            cycle += 1
            print(f"\n--- 第 {cycle} 轮 [{datetime.now().strftime('%H:%M:%S')}] ---")

            # 检查Cookie
            if not self.cm.read_from_chromium_db() or not self.cm.is_valid():
                print("[*] Cookie无效，启动刷新...")
                if not self.refresher.refresh_cookie():
                    print("[!] Cookie刷新失败，等待重试...")
                    time.sleep(30)
                    continue

            # 爬取目标页面
            for path in target_paths:
                self.spider.fetch_page(path)
                time.sleep(2)  # 请求间隔

            print(f"\n[*] 下一轮爬取将在 {self.interval}秒 后执行...")
            print("    按 Ctrl+C 停止")

            # 可中断的等待
            for _ in range(self.interval):
                if not self._running:
                    break
                time.sleep(1)

    def stop(self):
        self._running = False


# ============================================================
# 主程序
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="全自动微信网页爬虫 - Cookie自动获取+爬虫+过期刷新",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument("--daemon", "-d", action="store_true", help="后台守护模式（Cookie过期自动刷新）")
    parser.add_argument("--target", "-t", default="/", help="目标页面路径（默认: /）")
    parser.add_argument("--targets", default="", help="多个目标页面，逗号分隔")
    parser.add_argument("--interval", "-i", type=int, default=300, help="守护模式刷新间隔/秒（默认: 300）")
    parser.add_argument("--force-refresh", "-f", action="store_true", help="强制刷新Cookie（忽略现有Cookie）")
    parser.add_argument("--fetch-only", action="store_true", help="仅用现有Cookie爬取（不刷新）")

    args = parser.parse_args()

    print("╔══════════════════════════════════════════════════╗")
    print("║   全自动微信网页爬虫 v2.0                        ║")
    print("║   目标: beibeipiao.91kaquan.com                  ║")
    print("╚══════════════════════════════════════════════════╝")
    print(f"\n时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    # 初始化模块
    cm = CookieManager()
    refresher = CookieRefresher(cm)
    spider = WebSpider(cm)

    # 解析目标路径
    target_paths = []
    if args.targets:
        target_paths = [t.strip() for t in args.targets.split(",") if t.strip()]
    if args.target and args.target not in target_paths:
        target_paths.insert(0, args.target)
    if not target_paths:
        target_paths = ["/"]

    try:
        if args.force_refresh:
            # 强制刷新Cookie
            print("\n[模式] 强制刷新Cookie")
            if refresher.refresh_cookie():
                print("\n[✓] Cookie刷新成功!")
                for path in target_paths:
                    spider.fetch_page(path)
            else:
                print("\n[!] Cookie刷新失败")
                sys.exit(1)

        elif args.daemon:
            # 守护进程模式
            daemon = Daemon(cm, refresher, spider, interval=args.interval)
            print(f"\n[模式] 守护进程 (间隔 {args.interval}秒)")

            # 首次先获取Cookie
            if not cm.read_from_chromium_db() or not cm.is_valid():
                print("[*] 首次运行，获取Cookie...")
                refresher.refresh_cookie()

            daemon.run(target_paths)

        else:
            # 一次性爬取模式
            print("\n[模式] 一次性爬取")

            # Step 1: 尝试读取本地Cookie
            cookie_ok = False

            if not args.fetch_only:
                print("\n--- Step 1: 从微信本地数据库读取Cookie ---")
                if cm.read_from_chromium_db():
                    cookie_ok = cm.is_valid()

            # Step 2: 尝试从文件读取
            if not cookie_ok and not args.fetch_only:
                print("\n--- Step 2: 从Cookie文件读取 ---")
                if cm.read_from_file():
                    cookie_ok = cm.is_valid()

            # Step 3: 自动刷新Cookie
            if not cookie_ok and not args.fetch_only:
                print("\n--- Step 3: Cookie无效，自动刷新 ---")
                cookie_ok = refresher.refresh_cookie()

            if not cookie_ok:
                print("\n[!] 无法获取有效Cookie")
                print("    请确保微信PC端已登录，然后重新运行")
                print("    或使用 --force-refresh 强制刷新")
                sys.exit(1)

            # Step 4: 爬取目标页面
            print(f"\n--- Step 4: 开始爬取 ---")
            results = []
            for path in target_paths:
                result = spider.fetch_page(path)
                if result:
                    results.append((path, len(result)))

            # 汇总
            print(f"\n{'='*50}")
            print(f"  爬取完成!")
            print(f"  成功页面: {len(results)}/{len(target_paths)}")
            for path, size in results:
                print(f"    {path} ({size} 字符)")
            print(f"  输出目录: {OUTPUT_DIR}")
            print(f"  Cookie文件: {COOKIE_FILE}")
            print(f"{'='*50}")

    except KeyboardInterrupt:
        print("\n\n[*] 用户中断，正在清理...")
        refresher.stop_mitmdump()
        refresher.set_system_proxy(False)
        print("[*] 已恢复系统代理设置")


if __name__ == "__main__":
    main()
