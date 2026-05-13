# 微信浏览器网页爬取项目
# beibeipiao.91kaquan.com

## 项目说明
全自动爬取微信OAuth2.0保护网站的工具集。
Cookie过期时自动操控微信PC端刷新，全程零手动操作。

## 目录结构

微信浏览器网页爬取/
├── 贝贝票一键爬取.bat     ← 双击运行，选模式启动
├── 贝贝票商品数据.xlsx     ← 最新Excel数据报表
├── README.txt             ← 本文件
│
├── 爬虫脚本/
│   ├── smart_run.py       ← ★ 智能增量爬虫（主力，启动这个）
│   ├── spider.py          ← 全自动爬虫核心（Cookie管理+爬取+微信操控）
│   ├── export_excel.py    ← Excel导出模块（独立版）
│   ├── wechat_control.py  ← 微信PC自动化操控
│   ├── capture_wechat.py  ← mitmproxy抓包addon
│   ├── auto_spider.py     ← 早期集成版（备用）
│   └── wechat_spider.py   ← 初版多策略爬虫（备用）
│
├── 辅助工具/
│   ├── setup_proxy.bat    ← 开启系统代理
│   └── restore_proxy.bat  ← 关闭系统代理
│
└── 爬取数据/
    ├── fetched_pages/     ← 已爬取的HTML页面
    ├── latest_cookie.txt  ← 最新Cookie
    ├── probe_results_*.json ← 网站探测结果
    └── 贝贝票商品数据_*.xlsx ← 历史Excel报表

## 使用方法

### 方式1：一键启动（推荐）
  双击 "贝贝票一键爬取.bat" → 选择模式

### 方式2：命令行
  cd 爬虫脚本
  python smart_run.py              # 智能增量
  python smart_run.py --force      # 强制全量
  python smart_run.py --daemon     # 守护模式(4小时)
  python smart_run.py --daemon -i 7200  # 自定义2小时

## 前置条件
1. Python 3.12 + pip 包: requests, openpyxl, pyautogui, pyperclip, pygetwindow
2. mitmproxy (pip install mitmproxy)
3. 微信PC版已登录（后台运行即可）
4. 微信PC版内嵌浏览器DevTools已开启（注册表OpenDevTools=1）

## 技术栈
- 爬虫: requests + Cookie自动管理
- 微信操控: pyautogui + pyperclip + pygetwindow
- 抓包: mitmproxy 12.2.2
- 数据导出: openpyxl
- Cookie来源: 微信Chromium SQLite数据库 + mitmproxy抓包

## 网站信息
- 目标: https://beibeipiao.91kaquan.com
- 架构: ASP.NET MVC + 微信OAuth2.0
- AppID: wx01b9bfbeef13009c
- 数据: 14个商品分类，89个商品

## Excel报表包含
- Sheet 1: 商品总览（全部商品，按分类排列）
- Sheet 2: 分类汇总（各类统计：数量/可上传/已满/均价）
- Sheet 3: 可上传商品（筛选状态为"可上传"的商品）
- Sheet 4: 更新日志（累计记录每次操作）
