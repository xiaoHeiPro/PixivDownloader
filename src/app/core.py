# -*- coding: utf-8 -*-
"""
core.py — Pixiv 下载核心（纯逻辑，无 UI 依赖）

职责:
    1. 作品 ID 解析 / ajax 元数据请求 / 原图 URL 提取
    2. 带重试的流式下载、并发调度、zip 打包
    3. 配置读写（config/config.json，打包成 exe 后自动改用 exe 所在目录）

GUI 与 CLI 均调用 run_download()，互不感知；新增功能优先改这里。
"""

import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import requests

# ---------- 常量 ----------
AJAX_ILLUST = "https://www.pixiv.net/ajax/illust/{id}"
AJAX_PAGES = "https://www.pixiv.net/ajax/illust/{id}/pages"

BASE_HEADERS = {
    "Referer": "https://www.pixiv.net/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,ja;q=0.8",
    "Accept": "*/*",
}

MAX_RETRIES = 5
BACKOFF_BASE = 1.5
TIMEOUT = (10, 60)

_print_lock = threading.Lock()


class PixivError(Exception):
    """业务错误：直接以中文信息提示用户"""


def default_log(msg: str) -> None:
    """默认日志：打印到控制台，并同步写入日志文件（GUI 会传入自己的日志函数替换）"""
    with _print_lock:
        print(msg, flush=True)
    write_log_file(msg)


# ---------- 路径与配置 ----------
def project_root() -> str:
    """
    项目根目录:
    - PyInstaller 打包后: exe 所在目录（便携式，配置跟着 exe 走）
    - 源码运行: src/app/core.py 的三级上级，即项目根（与 exe 同目录，配置共用）
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


CONFIG_DIR = os.path.join(project_root(), "config")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
LOG_DIR = os.path.join(project_root(), "logs")

DEFAULT_CONFIG = {
    "output_dir": os.path.join(os.path.expanduser("~"), "Pictures", "Pixiv"),
    "workers": 3,
    "theme": "dark",          # dark / light，供 GUI 读取
    "color_mode": "system",   # 预留
}

# 可选登录 Cookie 文件：与配置一起放在 config 目录（用于 R-18 / 仅登录可见作品）
COOKIE_FILE = os.path.join(CONFIG_DIR, "pixivCookie.txt")

_log_file_lock = threading.Lock()


def _log_file_path() -> str:
    """日志文件：logs/pixiv_YYYYMMDD.log，按天归档"""
    return os.path.join(LOG_DIR, f"pixiv_{time.strftime('%Y%m%d')}.log")


def write_log_file(msg: str) -> None:
    """把一条日志追加写入当天的日志文件（GUI 与 CLI 共用）"""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with _log_file_lock:
            with open(_log_file_path(), "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def load_cookie() -> str:
    """
    读取 Cookie 文件；不存在或读不到返回空串（不报错）。
    兼容两种格式:
      - "PHPSESSID=xxx"（完整 Cookie 串）
      - "xxx"（仅 PHPSESSID 值，自动补前缀）
    """
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return ""
    if not text:
        return ""
    # 去掉可能的 "cookie = " 前缀
    m = re.search(r'cookie\s*[=:]\s*["\']?([^"\']+)', text, re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    # 已经是 键=值 形式则原样返回
    if re.match(r'^[^=;\s]+=.+', text):
        return text
    # 裸值则自动补 PHPSESSID= 前缀
    return f"PHPSESSID={text}"


def make_session() -> requests.Session:
    """创建带默认 Header 的会话；若存在 Cookie 文件则附带 Cookie"""
    s = requests.Session()
    s.headers.update(BASE_HEADERS)
    cookie = load_cookie()
    if cookie:
        s.headers["Cookie"] = cookie
    return s


def save_cookie(cookie: str) -> bool:
    """写入 Cookie 文件（供 GUI 设置入口使用）"""
    try:
        os.makedirs(os.path.dirname(COOKIE_FILE) or ".", exist_ok=True)
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            f.write(cookie.strip())
        return True
    except OSError:
        return False


def cookie_path() -> str:
    """Cookie 文件所在路径（展示给用户看）"""
    return COOKIE_FILE


def load_config() -> dict:
    """读取配置，缺失项用默认值补齐；文件损坏时返回默认配置"""
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            cfg.update({k: v for k, v in saved.items() if k in DEFAULT_CONFIG})
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    """写入配置，失败静默忽略"""
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


# ---------- 解析与请求 ----------
def extract_illust_id(text: str) -> str:
    """从 URL 或纯 ID 字符串中解析作品 ID"""
    text = text.strip()
    m = re.search(r"artworks/(\d+)", text)
    if m:
        return m.group(1)
    m = re.search(r"member_illust\.php.*illust_id=(\d+)", text)
    if m:
        return m.group(1)
    if re.fullmatch(r"\d+", text):
        return text
    raise PixivError(f"无法从输入中解析出作品 ID：「{text}」\n"
                     "请传入形如 https://www.pixiv.net/artworks/148731760 的链接，或纯数字 ID。")


def request_with_retry(session: requests.Session, method: str, url: str,
                       log_fn=default_log, **kwargs):
    """带指数退避的请求封装：网络异常 / 403 / 429 / 5xx 自动重试"""
    last_err = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = session.request(method, url, timeout=TIMEOUT, **kwargs)
            if resp.status_code == 404:
                raise PixivError("作品不存在、已被删除，或仅登录后可见（404）。")
            if resp.status_code in (403, 429) or resp.status_code >= 500:
                raise requests.HTTPError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            return resp
        except PixivError:
            raise
        except (requests.RequestException, requests.HTTPError) as e:
            last_err = e
            if attempt < MAX_RETRIES:
                sleep = min(BACKOFF_BASE * (2 ** (attempt - 1)), 30) + random.uniform(0, 1)
                log_fn(f"  [重试 {attempt}/{MAX_RETRIES - 1}] 请求失败（{e}），{sleep:.1f}s 后重试...")
                time.sleep(sleep)
    raise PixivError(f"请求多次失败，已放弃：{url}\n最后错误：{last_err}")


def get_original_urls(session: requests.Session, illust_id: str, log_fn=default_log):
    """获取作品全部原图 URL，返回 (urls, illust_type, title)"""
    resp = request_with_retry(session, "GET", AJAX_ILLUST.format(id=illust_id), log_fn)
    body = resp.json()
    if not body.get("body"):
        raise PixivError(f"接口返回异常：{body.get('message', '未知错误')}")

    meta = body["body"]
    title = meta.get("title", illust_id)
    page_count = int(meta.get("pageCount", 1))
    illust_type = int(meta.get("illustType", 0))  # 0=插画 1=漫画 2=动图

    if illust_type == 2:
        log_fn("提示：该作品是「动图(うごイラ)」，原图实际为打包的帧序列 zip，将按原图地址直接保存。")

    if page_count <= 1:
        url = (meta.get("urls") or {}).get("original")
        if not url:
            raise PixivError("未能获取到原图地址，作品可能仅登录后可见。")
        return [url], illust_type, title

    resp = request_with_retry(session, "GET", AJAX_PAGES.format(id=illust_id), log_fn)
    pages = (resp.json().get("body") or [])
    urls = [((p.get("urls") or {}).get("original")) for p in pages]
    urls = [u for u in urls if u]
    if not urls:
        raise PixivError(f"作品声明有 {page_count} 页，但未解析到任何原图地址。")
    return urls, illust_type, title


def get_work_meta(session: requests.Session, illust_id: str, log_fn=default_log) -> dict:
    """
    获取作品完整元数据（供 GUI 预览与下载命名用）。

    返回:
        {
          "id": 作品ID, "title": 标题, "author": 作者名, "illust_type": 0/1/2,
          "pages": [ {"original": 原图URL, "preview": 预览图URL,
                      "width": 原始宽, "height": 原始高}, ... ]
        }
    """
    resp = request_with_retry(session, "GET", AJAX_ILLUST.format(id=illust_id), log_fn)
    meta = (resp.json() or {}).get("body")
    if not meta:
        raise PixivError("接口返回异常：未取到作品数据。")

    title = meta.get("title", illust_id)
    author = meta.get("userName") or "unknown"
    illust_type = int(meta.get("illustType", 0))
    page_count = int(meta.get("pageCount", 1))

    pages = []
    if page_count <= 1:
        urls = meta.get("urls") or {}
        pages.append({
            "original": urls.get("original"),
            "preview": urls.get("regular") or urls.get("small"),
            "width": int(meta.get("width", 0)),
            "height": int(meta.get("height", 0)),
        })
    else:
        pages_raw = []
        try:
            resp = request_with_retry(session, "GET", AJAX_PAGES.format(id=illust_id), log_fn)
            pages_raw = resp.json().get("body") or []
        except PixivError:
            pass   # 个别作品（如部分 R-18）分页接口 404，走下面的推断兜底
        if pages_raw:
            for p in pages_raw:
                u = p.get("urls") or {}
                pages.append({
                    "original": u.get("original"),
                    "preview": u.get("regular") or u.get("small"),
                    "width": int(p.get("width", 0)),
                    "height": int(p.get("height", 0)),
                })
        else:
            # 兜底：首页原图 URL 是 ..._p0.jpg，按规律推断 p1..p{n-1}
            first = (meta.get("urls") or {}).get("original")
            if first and "_p0." in first:
                log_fn("提示：分页接口不可用，按首页地址推断各页原图 URL。")
                w0, h0 = int(meta.get("width", 0)), int(meta.get("height", 0))
                for i in range(page_count):
                    pages.append({
                        "original": first.replace("_p0.", f"_p{i}."),
                        "preview": None,
                        "width": w0, "height": h0,
                    })

    pages = [p for p in pages if p["original"]]
    if not pages:
        # R-18 等仅登录可见作品，匿名时拿不到任何图片地址
        hint = ""
        if not load_cookie():
            hint = "\n提示：这是 R-18 或仅登录可见作品，未登录拿不到图片地址。\n" \
                   "可在程序目录放一个 pixivCookie.txt（内容为该作品的登录 Cookie）后重试。"
        raise PixivError("未能获取到原图地址，作品可能仅登录后可见。" + hint)
    return {"id": illust_id, "title": title, "author": author,
            "illust_type": illust_type, "pages": pages}


def sanitize_filename(name: str, max_len: int = 100) -> str:
    """清理 Windows 非法字符（\\ / : * ? " < > |），去除首尾空格与结尾的点"""
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, "_")
    name = name.strip().rstrip(". ")
    return name[:max_len] or "unknown"


def work_folder_name(meta: dict) -> str:
    """统一命名：pixiv_{作品ID}_{作者}_{标题}"""
    return sanitize_filename(f"pixiv_{meta['id']}_{meta['author']}_{meta['title']}")


def ext_from_url(url: str, default: str = ".jpg") -> str:
    """从 URL 提取扩展名（原图可能是 jpg/png/gif）"""
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    return ext if ext in (".jpg", ".jpeg", ".png", ".gif") else default


def download_one(session: requests.Session, url: str, dest_path: str,
                 idx: int, total: int, log_fn=default_log) -> str:
    """流式下载单张图片到 dest_path"""
    tmp_path = dest_path + ".part"
    resp = request_with_retry(session, "GET", url, stream=True, log_fn=log_fn)
    try:
        with open(tmp_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    f.write(chunk)
        os.replace(tmp_path, dest_path)  # 原子替换，避免半截文件
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    size_kb = os.path.getsize(dest_path) / 1024
    log_fn(f"  [{idx}/{total}] 完成 {os.path.basename(dest_path)}（{size_kb:.1f} KB）")
    return dest_path


# ---------- 主流程 ----------
def run_download(target: str, out_dir: str, workers: int = 3,
                 log_fn=default_log, progress_cb=None) -> str:
    """
    下载作品全部原图。

    保存规则:
        {out_dir}/pixiv_{作品ID}_{作者}_{标题}/pixiv_{作品ID}_{作者}_{标题}_p{n}.{ext}
        （p0 起，单图作品同样使用文件夹，保持结构一致）

    返回作品文件夹路径；失败抛 PixivError。
    """
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    illust_id = extract_illust_id(target)
    log_fn(f"作品 ID：{illust_id}")

    session = make_session()

    meta = get_work_meta(session, illust_id, log_fn)
    urls = [p["original"] for p in meta["pages"]]
    total = len(urls)

    folder_name = work_folder_name(meta)
    folder = os.path.join(out_dir, folder_name)
    os.makedirs(folder, exist_ok=True)
    log_fn(f"《{meta['title']}》by {meta['author']} · 共 {total} 张")
    if progress_cb:
        progress_cb(0, total)

    dests = [os.path.join(folder, f"{folder_name}_p{i}{ext_from_url(u)}")
             for i, u in enumerate(urls)]

    failed = []
    done_count = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {
            pool.submit(download_one, session, u, dests[i], i + 1, total, log_fn): dests[i]
            for i, u in enumerate(urls)
        }
        for fut in as_completed(futures):
            try:
                fut.result()
            except Exception as e:
                failed.append((futures[fut], e))
            done_count += 1
            if progress_cb:
                progress_cb(done_count, total)

    for path, e in failed:
        log_fn(f"  下载失败：{os.path.basename(path)} -> {e}")

    if failed:
        raise PixivError(f"有 {len(failed)} 张图下载失败，已跳过；其余已保存到：{folder}")
    log_fn(f"全部完成：{folder}")
    return folder


def download_selected(meta: dict, indexes: list, out_dir: str,
                      workers: int = 3, log_fn=default_log, progress_cb=None) -> list:
    """
    下载用户在预览图中勾选的指定页原图。

    保存规则与「下载全部」一致（同一文件夹、同一命名），选中与全量可互相补齐：
        {out_dir}/pixiv_{作品ID}_{作者}_{标题}/..._p{n}.{ext}

    参数:
        meta    get_work_meta() 返回的完整元数据
        indexes 要下载的页码列表（从 0 开始）

    返回成功保存的文件路径列表；全部失败时抛 PixivError。
    """
    out_dir = os.path.abspath(out_dir)
    pages = meta["pages"]

    todo = [(i, pages[i]) for i in indexes if 0 <= i < len(pages)]
    total = len(todo)
    if total == 0:
        raise PixivError("没有可下载的图片（选中为空或页码越界）。")

    folder_name = work_folder_name(meta)
    folder = os.path.join(out_dir, folder_name)
    os.makedirs(folder, exist_ok=True)
    log_fn(f"开始下载选中的 {total} 张原图到 {folder_name} ...")

    session = make_session()

    results, failed = [], []
    done_count = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {}
        for seq, (idx, page) in enumerate(todo, start=1):
            dest = os.path.join(folder, f"{folder_name}_p{idx}{ext_from_url(page['original'])}")
            futures[pool.submit(download_one, session, page["original"],
                                dest, seq, total, log_fn)] = dest
        for fut in as_completed(futures):
            done_count += 1
            if progress_cb:
                progress_cb(done_count, total)
            try:
                results.append(fut.result())
            except Exception as e:
                failed.append((futures[fut], e))

    for path, e in failed:
        log_fn(f"  下载失败：{os.path.basename(path)} -> {e}")

    if not results:
        raise PixivError("选中的图片全部下载失败，请检查网络后重试。")
    if failed:
        log_fn(f"部分成功：{len(results)} 张已保存，{len(failed)} 张失败。")
    else:
        log_fn(f"选中图片全部完成（{len(results)} 张），保存于：{folder}")
    return results
