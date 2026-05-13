"""
微信网页爬虫 - 针对 beibeipiao.91kaquan.com
============================================

该网站使用微信OAuth2.0授权（snsapi_userinfo），只能在微信浏览器中打开。
访问流程：
  用户访问 → 重定向到 open.weixin.qq.com/oauth2/authorize → 微信授权 → 
  携带code回调 beibeipiao.91kaquan.com/Account/Login → 获取cookie → 正常访问

提供3种爬取策略：
  策略1: 手动Cookie模式（最简单，需在微信中抓包获取cookie）
  策略2: Selenium模拟微信浏览器（自动化，但可能被检测）
  策略3: 探测API接口（分析页面调用的后端API直接请求）

使用方法：
  python wechat_spider.py --mode cookie --cookie "你的cookie"
  python wechat_spider.py --mode selenium
  python wechat_spider.py --mode probe
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse, parse_qs, urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


# ============================================================
# 基础配置
# ============================================================

BASE_URL = "https://beibeipiao.91kaquan.com"
APP_ID = "wx01b9bfbeef13009c"  # 从OAuth URL中提取的微信公众号AppID

# 微信内置浏览器的User-Agent（iPhone版 & Android版）
WECHAT_UA_IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Mobile/15E148 MicroMessenger/8.0.47(0x18002f2f) "
    "NetType/WIFI Language/zh_CN"
)

WECHAT_UA_ANDROID = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/UQ1A.240205.002; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
    "Chrome/122.0.6261.64 Mobile Safari/537.36 "
    "MicroMessenger/8.0.47.2544(0x28002f35) "
    "NetType/WIFI Language/zh_CN"
)

# 微信OAuth2.0相关URL
WECHAT_OAUTH_URL = "https://open.weixin.qq.com/connect/oauth2/authorize"
WECHAT_ACCESS_TOKEN_URL = "https://api.weixin.qq.com/sns/oauth2/access_token"

# 输出目录
OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spider_output")


# ============================================================
# 工具函数
# ============================================================

def create_session(ua_type="iphone"):
    """创建带有微信UA的requests会话"""
    session = requests.Session()

    # 设置UA
    ua = WECHAT_UA_IPHONE if ua_type == "iphone" else WECHAT_UA_ANDROID
    session.headers.update({
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Referer": BASE_URL + "/",
        "Origin": BASE_URL,
    })

    # 重试策略
    retry = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    return session


def save_output(filename, content, is_binary=False):
    """保存爬取结果到文件"""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    filepath = os.path.join(OUTPUT_DIR, filename)

    if is_binary:
        with open(filepath, "wb") as f:
            f.write(content)
    else:
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(content)

    print(f"[✓] 已保存: {filepath}")
    return filepath


def print_separator(title):
    """打印分隔线"""
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


def extract_links(html, base_url=BASE_URL):
    """从HTML中提取所有链接"""
    links = re.findall(r'href=["\']([^"\']+)["\']', html)
    api_links = re.findall(r'(?:fetch|ajax|axios|\.get|\.post)\s*\(?["\']([^"\']+)["\']', html)
    all_links = set(links + api_links)
    return sorted(all_links)


def extract_api_endpoints(html):
    """从HTML/JS中提取可能的API接口"""
    patterns = [
        r'["\'](/api/[^"\']+)["\']',
        r'["\'](/Ajax/[^"\']+)["\']',
        r'["\'](/Handler/[^"\']+)["\']',
        r'["\'](/Service/[^"\']+)["\']',
        r'url:\s*["\']([^"\']+)["\']',
        r'action:\s*["\']([^"\']+)["\']',
        r'endpoint:\s*["\']([^"\']+)["\']',
        r'axios\.(\w+)\(["\']([^"\']+)["\']',
        r'fetch\(["\']([^"\']+)["\']',
        r'\$\.(?:get|post|ajax)\(["\']([^"\']+)["\']',
    ]

    endpoints = set()
    for pattern in patterns:
        matches = re.findall(pattern, html)
        for m in matches:
            if isinstance(m, tuple):
                endpoints.add(f"{m[0].upper()} {m[1]}")
            else:
                endpoints.add(m)

    return sorted(endpoints)


# ============================================================
# 策略1: 手动Cookie模式
# ============================================================

def mode_cookie(cookie_string, target_path="/"):
    """
    策略1: 使用手动获取的Cookie进行爬取

    使用步骤:
    1. 在手机微信中打开 beibeipiao.91kaquan.com
    2. 使用抓包工具（如 Charles/Fiddler/ mitmproxy）获取请求中的Cookie
    3. 将Cookie字符串传入此函数

    或者：
    1. 在微信中打开页面
    2. 使用微信开发者工具或 vConsole 查看网络请求
    3. 复制Cookie
    """
    print_separator("策略1: 手动Cookie模式")

    session = create_session()
    session.headers.update({"Cookie": cookie_string})

    # 1. 爬取首页
    print("[*] 正在爬取首页...")
    try:
        resp = session.get(BASE_URL + target_path, timeout=15, allow_redirects=True)
        print(f"    状态码: {resp.status_code}")
        print(f"    最终URL: {resp.url}")
        print(f"    内容长度: {len(resp.text)} 字符")

        if "open.weixin.qq.com" in resp.url:
            print("\n[!] Cookie已失效或无效，页面仍然重定向到了微信授权页面")
            print("    请重新获取有效的Cookie")
            return None

        if resp.status_code == 200:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            save_output(f"index_{timestamp}.html", resp.text)

            # 提取链接和API
            links = extract_links(resp.text)
            apis = extract_api_endpoints(resp.text)

            if links:
                print(f"\n[*] 发现 {len(links)} 个链接:")
                for link in links[:30]:
                    print(f"    - {link}")
                if len(links) > 30:
                    print(f"    ... 还有 {len(links)-30} 个链接")

            if apis:
                print(f"\n[*] 发现 {len(apis)} 个可能的API接口:")
                for api in apis[:20]:
                    print(f"    - {api}")

            return resp.text
        else:
            print(f"[!] 请求失败，状态码: {resp.status_code}")

    except Exception as e:
        print(f"[!] 请求异常: {e}")

    return None


# ============================================================
# 策略2: Selenium模拟微信浏览器
# ============================================================

def mode_selenium(target_path="/", headless=True):
    """
    策略2: 使用Selenium模拟微信内置浏览器

    注意: 纯Selenium无法通过微信OAuth授权（需要真实微信环境），
    但可以用来:
    - 分析页面结构和JS逻辑
    - 配合已登录的浏览器Profile进行爬取
    - 模拟微信UA绕过简单的UA检测
    """
    print_separator("策略2: Selenium模拟微信浏览器")

    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
    except ImportError:
        print("[!] 需要安装selenium:")
        print("    pip install selenium")
        return None

    print("[*] 配置Chrome浏览器模拟微信环境...")

    options = Options()

    if headless:
        options.add_argument("--headless=new")

    # 模拟微信浏览器UA
    options.add_argument(f"--user-agent={WECHAT_UA_ANDROID}")

    # 反检测配置
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=412,915")  # 手机屏幕尺寸
    options.add_argument("--enable-mobile-emulation")

    # 移除webdriver标记
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    try:
        driver = webdriver.Chrome(options=options)
    except Exception as e:
        print(f"[!] Chrome驱动初始化失败: {e}")
        print("    请确保已安装Chrome浏览器和对应版本的ChromeDriver")
        print("    pip install webdriver-manager")
        return None

    # 反检测JS注入
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
        "source": """
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en']});
            // 模拟微信环境
            window.__wxjs_environment = 'miniprogram';
        """
    })

    try:
        # 访问目标页面
        url = BASE_URL + target_path
        print(f"[*] 正在访问: {url}")
        driver.get(url)

        # 等待页面加载
        time.sleep(3)

        current_url = driver.current_url
        print(f"    当前URL: {current_url}")
        print(f"    页面标题: {driver.title}")

        # 检查是否被重定向到微信授权
        if "open.weixin.qq.com" in current_url:
            print("\n[!] 页面已重定向到微信OAuth授权页面")
            print("    这说明纯Selenium无法绕过微信OAuth")
            print("\n[*] 尝试分析页面内容...")

            page_source = driver.page_source
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            save_output(f"wechat_oauth_{timestamp}.html", page_source)

            # 提取授权参数
            print("\n[*] OAuth授权参数:")
            print(f"    AppID: {APP_ID}")
            print(f"    Scope: snsapi_userinfo")
            print(f"    Redirect URI: {BASE_URL}/Account/Login")

        else:
            # 成功访问，保存页面
            page_source = driver.page_source
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            save_output(f"page_{timestamp}.html", page_source)

            # 提取页面信息
            links = extract_links(page_source)
            apis = extract_api_endpoints(page_source)

            if links:
                print(f"\n[*] 发现 {len(links)} 个链接")
                for link in links[:20]:
                    print(f"    - {link}")

            if apis:
                print(f"\n[*] 发现 {len(apis)} 个API接口")
                for api in apis[:20]:
                    print(f"    - {api}")

            # 尝试获取网络请求日志
            try:
                logs = driver.get_log("performance")
                api_requests = []
                for log in logs:
                    msg = json.loads(log["message"])["message"]
                    if msg["method"] == "Network.requestWillBeSent":
                        req_url = msg["params"]["request"]["url"]
                        if BASE_URL in req_url:
                            api_requests.append(req_url)

                if api_requests:
                    print(f"\n[*] 捕获到 {len(api_requests)} 个API请求:")
                    for req in set(api_requests):
                        print(f"    - {req}")
                    save_output(f"api_requests_{timestamp}.json", json.dumps(list(set(api_requests)), indent=2, ensure_ascii=False))
            except Exception:
                pass

        # 截图
        screenshot_path = os.path.join(OUTPUT_DIR, f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png")
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        driver.save_screenshot(screenshot_path)
        print(f"\n[✓] 截图已保存: {screenshot_path}")

    except Exception as e:
        print(f"[!] Selenium执行异常: {e}")
    finally:
        driver.quit()
        print("\n[*] 浏览器已关闭")

    return None


# ============================================================
# 策略3: 探测API接口
# ============================================================

def mode_probe():
    """
    策略3: 主动探测网站的API接口和页面结构

    不需要登录，通过分析：
    - 常见的Web路径（robots.txt, sitemap.xml等）
 - 猜测常见的API路径
    - 分析OAuth回调的参数
    """
    print_separator("策略3: 探测API接口")

    session = create_session()

    # 1. 探测常见路径
    print("[*] 探测常见路径...")
    common_paths = [
        "/robots.txt",
        "/sitemap.xml",
        "/favicon.ico",
        "/api",
        "/api/v1",
        "/api/v2",
        "/api/home",
        "/api/index",
        "/api/list",
        "/api/user",
        "/api/ticket",
        "/api/order",
        "/api/product",
        "/api/goods",
        "/api/config",
        "/Home/Index",
        "/Home/About",
        "/Account/Login",
        "/Account/Register",
        "/Account/Info",
        "/Account/GetUserInfo",
        "/Ticket/List",
        "/Ticket/Detail",
        "/Order/List",
        "/Order/Detail",
        "/Product/List",
        "/Goods/List",
        "/Pay/Index",
        "/Pay/Callback",
        "/WeChat/Config",
        "/WeChat/JsApi",
        "/swagger/index.html",
        "/swagger/v1/swagger.json",
        "/api-docs",
        "/health",
        "/.well-known/",
    ]

    found_paths = []
    for path in common_paths:
        url = BASE_URL + path
        try:
            resp = session.get(url, timeout=8, allow_redirects=False)
            status = resp.status_code
            redirect = resp.headers.get("Location", "")

            if status != 404:
                found_paths.append({
                    "path": path,
                    "status": status,
                    "redirect": redirect[:100] if redirect else "",
                    "size": len(resp.text),
                })

                status_icon = "✓" if status == 200 else "→" if status in (301, 302) else "?"
                extra = f" → {redirect[:80]}" if redirect else f" ({resp.text[:50]}...)"
                print(f"    [{status_icon}] {path} - HTTP {status}{extra}")

        except Exception as e:
            pass  # 忽略超时等错误

    if found_paths:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        save_output(f"probe_results_{timestamp}.json",
                    json.dumps(found_paths, indent=2, ensure_ascii=False))

    # 2. 分析OAuth回调流程
    print(f"\n[*] 分析OAuth回调流程...")
    print(f"    AppID: {APP_ID}")
    print(f"    授权方式: snsapi_userinfo (需用户手动确认)")
    print(f"    回调地址: {BASE_URL}/Account/Login")
    print(f"    ")
    print(f"    完整流程:")
    print(f"    1. 用户访问 {BASE_URL}")
    print(f"    2. 服务器302重定向到微信OAuth授权")
    print(f"    3. 微信授权后携带code回调到 /Account/Login?code=xxx")
    print(f"    4. 服务器用code换取access_token和用户信息")
    print(f"    5. 设置登录Cookie，完成认证")

    # 3. 尝试模拟OAuth回调（测试code参数）
    print(f"\n[*] 尝试模拟OAuth回调...")
    test_code = "test_code_12345"
    callback_url = f"{BASE_URL}/Account/Login?code={test_code}&state="
    try:
        resp = session.get(callback_url, timeout=10, allow_redirects=False)
        print(f"    回调响应状态: {resp.status_code}")
        if resp.status_code in (301, 302):
            print(f"    重定向到: {resp.headers.get('Location', '')}")
        elif resp.status_code == 200:
            print(f"    响应内容: {resp.text[:200]}")
        else:
            print(f"    响应: HTTP {resp.status_code}")
    except Exception as e:
        print(f"    请求失败: {e}")

    # 4. 尝试POST请求常见API
    print(f"\n[*] 尝试POST常见API端点...")
    post_endpoints = [
        "/Account/Login",
        "/api/user/login",
        "/api/user/info",
        "/api/ticket/list",
        "/api/order/list",
        "/api/home/index",
        "/Home/GetData",
        "/Home/GetList",
    ]

    for endpoint in post_endpoints:
        url = BASE_URL + endpoint
        try:
            # 尝试JSON请求
            resp = session.post(url, json={}, timeout=8, allow_redirects=False)
            if resp.status_code != 404:
                print(f"    [POST] {endpoint} - HTTP {resp.status_code}")
                try:
                    data = resp.json()
                    print(f"           响应: {json.dumps(data, ensure_ascii=False)[:150]}")
                except Exception:
                    if resp.text:
                        print(f"           响应: {resp.text[:100]}")
        except Exception:
            pass

    # 5. 总结
    print(f"\n{'='*60}")
    print(f"  探测总结")
    print(f"{'='*60}")
    print(f"  发现有效路径: {len(found_paths)} 个")
    for fp in found_paths:
        print(f"    {fp['path']} (HTTP {fp['status']})")

    print(f"\n  推荐下一步:")
    print(f"    1. 在微信中打开网站，使用抓包工具(Charles/Fiddler)捕获完整请求")
    print(f"    2. 获取登录后的Cookie，使用策略1(cookie模式)进行爬取")
    print(f"    3. 关注API接口路径，直接请求API获取JSON数据")

    return found_paths


# ============================================================
# 策略4: 使用 mitmproxy 代理抓包辅助模式
# ============================================================

def mode_intercept():
    """
    策略4: 输出mitmproxy脚本，用于在手机微信中代理抓包

    使用步骤:
    1. 在电脑上运行mitmproxy
    2. 手机设置代理指向电脑IP
    3. 在微信中正常打开网页
    4. mitmproxy自动捕获所有请求和Cookie
    """
    print_separator("策略4: 生成mitmproxy抓包脚本")

    script_content = '''"""
mitmproxy 抓包脚本 - 用于捕获微信网页请求
==========================================
使用方法:
    mitmdump -s capture_wechat.py -p 8080

然后在手机上:
    1. 安装mitmproxy证书 (http://mitm.it)
    2. 设置WiFi代理为电脑IP:8080
    3. 在微信中打开目标网页
    4. 所有请求将被保存到 wechat_captures/ 目录
"""

import json
import os
import time
from datetime import datetime
from mitmproxy import http

TARGET_DOMAIN = "beibeipiao.91kaquan.com"
OUTPUT_DIR = "wechat_captures"

class WeChatCapture:
    def __init__(self):
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        self.request_count = 0

    def request(self, flow: http.HTTPFlow):
        """捕获请求"""
        if TARGET_DOMAIN in flow.request.pretty_host:
            self.request_count += 1
            timestamp = datetime.now().strftime("%H%M%S")
            filename = f"{timestamp}_req_{self.request_count}"

            req_data = {
                "method": flow.request.method,
                "url": flow.request.pretty_url,
                "headers": dict(flow.request.headers),
                "content": flow.request.get_text() or "",
            }

            filepath = os.path.join(OUTPUT_DIR, f"{filename}.json")
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(req_data, f, indent=2, ensure_ascii=False)

            print(f"[REQ] {flow.request.method} {flow.request.pretty_url}")

            # 特别关注Cookie
            cookie = flow.request.headers.get("Cookie", "")
            if cookie:
                cookie_file = os.path.join(OUTPUT_DIR, "latest_cookie.txt")
                with open(cookie_file, "w") as f:
                    f.write(cookie)
                print(f"  [COOKIE] 已保存到 {cookie_file}")

    def response(self, flow: http.HTTPFlow):
        """捕获响应"""
        if TARGET_DOMAIN in flow.request.pretty_host:
            timestamp = datetime.now().strftime("%H%M%S")

            resp_data = {
                "status": flow.response.status_code,
                "url": flow.request.pretty_url,
                "headers": dict(flow.response.headers),
                "content": flow.response.get_text() or "",
            }

            filepath = os.path.join(OUTPUT_DIR, f"{timestamp}_resp.json")
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(resp_data, f, indent=2, ensure_ascii=False)

            print(f"[RESP] {flow.response.status_code} {flow.request.pretty_url} ({len(flow.response.content)} bytes)")

            # 保存HTML页面
            content_type = flow.response.headers.get("Content-Type", "")
            if "text/html" in content_type and flow.response.status_code == 200:
                html_file = os.path.join(OUTPUT_DIR, f"{timestamp}_page.html")
                with open(html_file, "w", encoding="utf-8") as f:
                    f.write(flow.response.get_text())
                print(f"  [HTML] 已保存到 {html_file}")

            # 保存JSON响应
            if "application/json" in content_type:
                json_file = os.path.join(OUTPUT_DIR, f"{timestamp}_api.json")
                with open(json_file, "w", encoding="utf-8") as f:
                    try:
                        data = flow.response.json()
                        json.dump(data, f, indent=2, ensure_ascii=False)
                    except Exception:
                        f.write(flow.response.get_text() or "")
                print(f"  [API] 已保存到 {json_file}")

addons = [WeChatCapture()]
'''

    # 保存mitmproxy脚本
    filepath = save_output("capture_wechat.py", script_content)

    print("[*] mitmproxy抓包脚本已生成!")
    print(f"    文件路径: {filepath}")
    print()
    print("[*] 使用步骤:")
    print("    1. 安装mitmproxy: pip install mitmproxy")
    print("    2. 运行: mitmdump -s spider_output/capture_wechat.py -p 8080")
    print("    3. 手机WiFi代理设置为: 电脑IP:8080")
    print("    4. 手机浏览器打开 http://mitm.it 安装证书")
    print("    5. 在微信中打开 beibeipiao.91kaquan.com")
    print("    6. 抓包完成后查看 spider_output/wechat_captures/ 目录")
    print("    7. 使用抓到的Cookie运行策略1进行爬取")

    return filepath


# ============================================================
# 策略5: 微信开发者工具辅助模式
# ============================================================

def mode_guide():
    """打印完整的微信网页爬取指南"""
    print_separator("微信网页爬取完整指南")

    guide = """
╔══════════════════════════════════════════════════════════════╗
║            微信专属网页爬取指南                               ║
╚══════════════════════════════════════════════════════════════╝

目标网站: beibeipiao.91kaquan.com
AppID: wx01b9bfbeef13009c
授权方式: snsapi_userinfo (需要用户确认授权)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

【方案A】抓包获取Cookie（推荐，最稳定）

  1. 在电脑上安装抓包工具:
     - Charles (macOS/Windows): https://www.charlesproxy.com/
     - Fiddler (Windows): https://www.telerik.com/fiddler
     - mitmproxy (跨平台): pip install mitmproxy

  2. 手机配置:
     - 确保手机和电脑在同一WiFi
     - 手机WiFi代理设置为电脑IP:端口
     - 安装抓包工具的CA证书 (http://mitm.it)

  3. 在微信中正常打开目标网页，完成授权登录

  4. 在抓包工具中找到对 beibeipiao.91kaquan.com 的请求
     → 复制Cookie头

  5. 运行爬虫:
     python wechat_spider.py --mode cookie --cookie "复制的Cookie"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

【方案B】mitmproxy自动抓包（自动化）

  1. pip install mitmproxy
  2. python wechat_spider.py --mode intercept  # 生成脚本
  3. mitmdump -s spider_output/capture_wechat.py -p 8080
  4. 手机代理 → 微信打开网页 → 自动保存所有请求

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

【方案C】Selenium + 微信开发者工具

  1. 下载微信开发者工具: https://developers.weixin.qq.com/miniprogram/dev/devtools/download.html
  2. 使用公众号网页调试功能
  3. 在开发者工具中打开目标URL
  4. 手动完成授权后，从Network面板获取Cookie和API

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

【方案D】通过微信公众平台API（需管理员权限）

  如果你是该公众号的管理员，可以:
  1. 使用AppID和AppSecret获取access_token
  2. 通过微信API直接获取数据
  3. 不需要模拟浏览器

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

⚠️ 注意事项:
  - Cookie通常有有效期（几小时到几天），过期需重新获取
  - 请求频率不要太高，避免被封IP
  - 仅用于个人学习研究，请遵守相关法律法规
"""
    print(guide)
    return guide


# ============================================================
# 主程序入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="微信网页爬虫 - beibeipiao.91kaquan.com",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用示例:
  # 探测网站结构和API（无需Cookie）
  python wechat_spider.py --mode probe

  # 使用抓包获取的Cookie爬取
  python wechat_spider.py --mode cookie --cookie "你的Cookie字符串"

  # 使用Selenium模拟浏览器
  python wechat_spider.py --mode selenium

  # 生成mitmproxy抓包脚本
  python wechat_spider.py --mode intercept

  # 查看完整爬取指南
  python wechat_spider.py --mode guide
        """
    )

    parser.add_argument(
        "--mode", "-m",
        choices=["cookie", "selenium", "probe", "intercept", "guide"],
        default="probe",
        help="爬取模式: cookie(手动Cookie), selenium(模拟浏览器), probe(探测API), intercept(生成抓包脚本), guide(使用指南)"
    )

    parser.add_argument(
        "--cookie", "-c",
        type=str,
        default="",
        help="Cookie字符串（cookie模式必须）"
    )

    parser.add_argument(
        "--path", "-p",
        type=str,
        default="/",
        help="目标路径（默认: /）"
    )

    parser.add_argument(
        "--no-headless",
        action="store_true",
        help="Selenium使用有头模式（显示浏览器窗口）"
    )

    args = parser.parse_args()

    print("╔══════════════════════════════════════════════════════════════╗")
    print("║          微信网页爬虫 v1.0                                  ║")
    print("║          目标: beibeipiao.91kaquan.com                      ║")
    print("╚══════════════════════════════════════════════════════════════╝")
    print(f"\n时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"模式: {args.mode}")

    if args.mode == "probe":
        mode_probe()

    elif args.mode == "cookie":
        if not args.cookie:
            print("\n[!] Cookie模式需要提供Cookie字符串")
            print("    使用: python wechat_spider.py --mode cookie --cookie '你的Cookie'")
            print("\n    获取Cookie方法:")
            print("    1. 在微信中打开网页")
            print("    2. 使用Charles/Fiddler抓包获取Cookie")
            print("    3. 或者运行 --mode guide 查看详细指南")
            sys.exit(1)
        mode_cookie(args.cookie, args.path)

    elif args.mode == "selenium":
        mode_selenium(args.path, headless=not args.no_headless)

    elif args.mode == "intercept":
        mode_intercept()

    elif args.mode == "guide":
        mode_guide()

    print(f"\n[*] 输出目录: {OUTPUT_DIR}")
    print("[*] 完成!")


if __name__ == "__main__":
    main()
