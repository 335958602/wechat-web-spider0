
import os
T = "beibeipiao.91kaquan.com"
O = r"C:\Users\Administrator\Desktop\微信浏览器网页爬取\爬虫脚本\spider_output\_mitm_cookies.txt"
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
