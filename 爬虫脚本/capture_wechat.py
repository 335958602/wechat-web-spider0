"""
mitmproxy 抓包脚本 - 专为 Windows 微信客户端抓取 beibeipiao.91kaquan.com
============================================================================

功能：
  1. 自动拦截目标网站的所有请求和响应
  2. 自动保存 Cookie（实时更新到 latest_cookie.txt）
  3. 保存所有 HTML 页面和 JSON API 响应
  4. 生成可读的抓包日志
  5. 抓包完成后可直接用 Cookie 运行 wechat_spider.py

使用方法：
  1. 启动代理：   mitmdump -s capture_wechat.py -p 8080 --set block_global=false
  2. 设置系统代理：运行 setup_proxy.bat 或手动设置
  3. 安装证书：   浏览器打开 http://mitm.it 安装证书
  4. 微信打开网页：在微信中打开 beibeipiao.91kaquan.com
  5. 完成后恢复：  运行 restore_proxy.bat 或手动关闭系统代理
"""

import json
import os
import re
import time
from datetime import datetime
from mitmproxy import http

# ============================================================
# 配置
# ============================================================

TARGET_DOMAIN = "beibeipiao.91kaquan.com"
WECHAT_DOMAINS = [
    "beibeipiao.91kaquan.com",
    "open.weixin.qq.com",
    "api.weixin.qq.com",
]

# 输出目录（和爬虫脚本同目录）
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "spider_output", "wechat_captures")


class WeChatCapture:
    def __init__(self):
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        self.request_count = 0
        self.session_cookies = {}

        # 创建日志文件
        self.log_file = os.path.join(OUTPUT_DIR, "capture_log.txt")
        self._log("=" * 60)
        self._log(f"mitmproxy 抓包启动 - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        self._log(f"目标域名: {TARGET_DOMAIN}")
        self._log(f"输出目录: {OUTPUT_DIR}")
        self._log("=" * 60)

        print(f"\n{'='*60}")
        print(f"  微信抓包已启动，等待微信请求...")
        print(f"  目标: {TARGET_DOMAIN}")
        print(f"  输出: {OUTPUT_DIR}")
        print(f"{'='*60}\n")

    def _log(self, msg):
        """写入日志"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {msg}\n"
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(line)

    def _save_cookie(self, cookie_str):
        """保存最新Cookie到文件"""
        cookie_file = os.path.join(OUTPUT_DIR, "latest_cookie.txt")
        with open(cookie_file, "w", encoding="utf-8") as f:
            f.write(cookie_str)
        return cookie_file

    def request(self, flow: http.HTTPFlow):
        """捕获所有请求"""
        host = flow.request.pretty_host

        # 只处理目标相关域名
        is_target = any(domain in host for domain in WECHAT_DOMAINS)
        if not is_target:
            return

        self.request_count += 1
        timestamp = datetime.now().strftime("%H%M%S")
        method = flow.request.method
        url = flow.request.pretty_url

        # 打印请求信息
        prefix = "🎯" if TARGET_DOMAIN in host else "📎"
        print(f"  {prefix} [{method}] {url}")
        self._log(f"[REQ #{self.request_count}] {method} {url}")

        # 提取并保存Cookie
        cookie_header = flow.request.headers.get("Cookie", "")
        if cookie_header and TARGET_DOMAIN in host:
            cookie_file = self._save_cookie(cookie_header)
            self._log(f"  Cookie 已保存 ({len(cookie_header)} 字符)")

            # 解析Cookie键值对
            cookies = {}
            for item in cookie_header.split(";"):
                item = item.strip()
                if "=" in item:
                    k, v = item.split("=", 1)
                    cookies[k.strip()] = v.strip()
            self.session_cookies.update(cookies)

            print(f"    🍪 Cookie 已自动保存 ({len(cookies)} 个键)")

        # 保存完整请求数据
        req_data = {
            "timestamp": datetime.now().isoformat(),
            "method": method,
            "url": url,
            "headers": dict(flow.request.headers),
            "content_type": flow.request.headers.get("Content-Type", ""),
            "content": flow.request.get_text() or "",
        }

        req_file = os.path.join(OUTPUT_DIR, f"{timestamp}_req_{self.request_count}.json")
        with open(req_file, "w", encoding="utf-8") as f:
            json.dump(req_data, f, indent=2, ensure_ascii=False)

        # 特别关注：如果是OAuth回调，记录code
        if "Account/Login" in url and "code=" in url:
            code_match = re.search(r"code=([^&]+)", url)
            if code_match:
                code = code_match.group(1)
                self._log(f"  ⚡ 发现OAuth授权码: {code}")
                print(f"    ⚡ 发现微信OAuth授权码: {code}")

    def response(self, flow: http.HTTPFlow):
        """捕获所有响应"""
        host = flow.request.pretty_host

        is_target = any(domain in host for domain in WECHAT_DOMAINS)
        if not is_target:
            return

        timestamp = datetime.now().strftime("%H%M%S")
        method = flow.request.method
        url = flow.request.pretty_url
        status = flow.response.status_code
        content_type = flow.response.headers.get("Content-Type", "")
        size = len(flow.response.content)

        # 打印响应信息
        icon = "✅" if status == 200 else "⚠️" if status < 400 else "❌"
        print(f"  {icon} [{status}] {method} {url} ({size} bytes)")
        self._log(f"[RESP] {status} {method} {url} ({size} bytes)")

        # 保存响应头中的Set-Cookie
        set_cookies = flow.response.headers.get_all("Set-Cookie")
        if set_cookies:
            self._log(f"  Set-Cookie: {len(set_cookies)} 个")
            for sc in set_cookies:
                print(f"    🍪 Set-Cookie: {sc[:80]}...")

        # 保存HTML页面
        if "text/html" in content_type and status == 200 and TARGET_DOMAIN in host:
            html_content = flow.response.get_text()
            if html_content:
                html_file = os.path.join(OUTPUT_DIR, f"{timestamp}_page.html")
                with open(html_file, "w", encoding="utf-8") as f:
                    f.write(html_content)
                print(f"    📄 HTML已保存 ({len(html_content)} 字符)")
                self._log(f"  HTML已保存: {html_file}")

                # 分析HTML内容
                title_match = re.search(r"<title>(.*?)</title>", html_content, re.IGNORECASE)
                if title_match:
                    title = title_match.group(1)
                    print(f"    📋 页面标题: {title}")

                # 提取API接口
                api_patterns = [
                    r'url:\s*["\']([^"\']+)["\']',
                    r'\$\.(?:get|post|ajax)\(["\']([^"\']+)["\']',
                    r'axios\.\w+\(["\']([^"\']+)["\']',
                    r'fetch\(["\']([^"\']+)["\']',
                    r'["\'](/api/[^"\']+)["\']',
                ]
                apis = set()
                for pattern in api_patterns:
                    matches = re.findall(pattern, html_content)
                    apis.update(matches)

                if apis:
                    print(f"    🔗 发现 {len(apis)} 个API端点:")
                    for api in sorted(apis)[:15]:
                        print(f"       - {api}")
                    self._log(f"  发现API: {sorted(apis)}")

        # 保存JSON API响应
        if ("application/json" in content_type or "text/json" in content_type) and TARGET_DOMAIN in host:
            try:
                json_data = flow.response.json()
                json_file = os.path.join(OUTPUT_DIR, f"{timestamp}_api.json")
                with open(json_file, "w", encoding="utf-8") as f:
                    json.dump(json_data, f, indent=2, ensure_ascii=False)

                preview = json.dumps(json_data, ensure_ascii=False)[:150]
                print(f"    📊 API JSON已保存: {preview}...")
                self._log(f"  API JSON已保存: {json_file}")
            except Exception:
                pass

        # 保存JavaScript文件（可能包含API路由）
        if "javascript" in content_type and status == 200 and TARGET_DOMAIN in host:
            js_content = flow.response.get_text()
            if js_content and len(js_content) > 100:
                js_file = os.path.join(OUTPUT_DIR, f"{timestamp}_script.js")
                with open(js_file, "w", encoding="utf-8") as f:
                    f.write(js_content)
                print(f"    📜 JS已保存 ({len(js_content)} 字符)")
                self._log(f"  JS已保存: {js_file}")

    def done(self):
        """抓包结束时的总结"""
        self._log("=" * 60)
        self._log(f"抓包结束 - 共捕获 {self.request_count} 个请求")
        self._log(f"Cookie数量: {len(self.session_cookies)}")
        self._log("=" * 60)

        # 保存汇总的Cookie信息
        if self.session_cookies:
            summary = {
                "total_requests": self.request_count,
                "cookies": self.session_cookies,
                "cookie_keys": list(self.session_cookies.keys()),
            }
            summary_file = os.path.join(OUTPUT_DIR, "session_summary.json")
            with open(summary_file, "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=2, ensure_ascii=False)

            print(f"\n{'='*60}")
            print(f"  抓包完成！共 {self.request_count} 个请求")
            print(f"  Cookie键: {', '.join(self.session_cookies.keys())}")
            print(f"  Cookie已保存到: {os.path.join(OUTPUT_DIR, 'latest_cookie.txt')}")
            print(f"")
            print(f"  下一步运行:")
            cookie_file = os.path.join(OUTPUT_DIR, "latest_cookie.txt")
            print(f'  python wechat_spider.py --mode cookie --cookie "$(cat {cookie_file})"')
            print(f"{'='*60}")


addons = [WeChatCapture()]
