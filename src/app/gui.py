# -*- coding: utf-8 -*-
"""
gui.py — 桌面端界面（CustomTkinter · 极简白色风格）

设计规范（MINIMAL 主题）:
    - 纯白背景，浅灰卡片，无深色块、无渐变、无重阴影
    - 主文字 #1A1A1A，次要文字 #999999
    - 次要按钮白底细边框（悬浮浅灰），主操作按钮纯黑填充
    - 间距统一 8/16/24，圆角 4~8px，扁平化组件
    - 界面与下载核心解耦：只通过 core.* 函数 + 回调交互
"""

import io
import os
import queue
import threading
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageDraw
import customtkinter as ctk

from app.core import (run_download, load_config, save_config,
                      extract_illust_id, get_work_meta, download_selected,
                      make_session, save_cookie, cookie_path,
                      write_log_file, PixivError)

# ---------- 极简主题：想调风格改这里 ----------
MINIMAL = {
    # 颜色
    "bg": "#FFFFFF",            # 纯白背景
    "card": "#F5F5F5",          # 卡片/面板浅灰
    "border": "#E5E5E5",        # 细边框
    "text": "#1A1A1A",          # 主文字
    "text_sub": "#999999",      # 次要文字
    "accent": "#111111",        # 强调色（主按钮）
    "accent_hover": "#333333",
    "hover": "#F5F5F5",         # 次按钮悬浮
    "select_blue": "#7EB8F0",   # 选中态淡蓝边框
    "anim_ms": 55,              # 动画分帧间隔（4 帧 ≈ 0.22s，ease-out）
    # 字体
    "font_title": ("Microsoft YaHei UI", 18, "bold"),
    "font_normal": ("Microsoft YaHei UI", 13),
    "font_small": ("Microsoft YaHei UI", 11),
    # 几何
    "radius": 6,                # 圆角 4~8
    "pad_s": 8, "pad_m": 16, "pad_l": 24,
    "content_width": 760,       # 内容区最大宽度（居中）
    "thumb_size": 140,
    "thumb_columns": 5,
}


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        ctk.set_appearance_mode("light")          # 极简白，固定浅色
        ctk.set_default_color_theme("blue")       # 控件底色全部手动覆盖

        self.title("Pixiv 下载器")
        self.geometry("860x660")
        self.minsize(680, 540)
        self.configure(fg_color=MINIMAL["bg"])

        self.msg_queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.probe_worker: threading.Thread | None = None

        # 预览区状态
        self.work_meta: dict | None = None
        self.page_selection: set[int] = set()
        self._thumb_refs: dict[str, ctk.CTkImage] = {}   # idx 常态 / "idx_hover" 悬停放大版
        self._thumb_labels: dict[int, ctk.CTkLabel] = {}
        self._thumb_cells: dict[int, ctk.CTkFrame] = {}
        self._thumb_base: dict[int, Image.Image] = {}    # 2x 基础图（合成选中态用）
        self._thumb_btns: dict[int, ctk.CTkLabel] = {}
        self._thumb_current: dict[int, ctk.CTkImage] = {}  # 当前显示的图（防 GC）
        self._anim_after: dict[int, str] = {}            # 选中动画的 after 任务 id
        self._thumb_session = make_session()
        self._loading_seq = 0
        self._log_visible = False

        self._build_header()
        self._build_input_card()
        self._build_work_info_row()
        self._build_preview_panel()
        self._build_action_bar()
        self._build_settings_row()
        self._build_status_bar()

        self.after(100, self._poll_queue)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ================= 布局区块 =================
    def _build_header(self):
        """页头：标题 + 副标题，居中大留白"""
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=MINIMAL["pad_l"], pady=(MINIMAL["pad_l"], MINIMAL["pad_m"]))
        ctk.CTkLabel(head, text="Pixiv 下载器", font=MINIMAL["font_title"],
                     text_color=MINIMAL["text"]).pack()
        ctk.CTkLabel(head, text="粘贴公开作品链接 · 点选预览图 · 下载原图",
                     font=MINIMAL["font_small"],
                     text_color=MINIMAL["text_sub"]).pack(pady=(2, 0))

    def _build_input_card(self):
        """输入卡片：白底细边框，圆角 6"""
        card = ctk.CTkFrame(self, fg_color=MINIMAL["bg"],
                            corner_radius=MINIMAL["radius"])
        card.pack(fill="x", padx=MINIMAL["pad_l"])
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=1, pady=1)

        self.url_var = tk.StringVar()
        self.url_entry = ctk.CTkEntry(
            inner, textvariable=self.url_var, font=MINIMAL["font_normal"],
            height=40, corner_radius=MINIMAL["radius"],
            fg_color=MINIMAL["bg"], border_color=MINIMAL["border"],
            border_width=1, text_color=MINIMAL["text"],
            placeholder_text="https://www.pixiv.net/artworks/…",
            placeholder_text_color=MINIMAL["text_sub"])
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, MINIMAL["pad_s"]))
        self.url_entry.bind("<Return>", lambda e: self.start_download())
        self.url_var.trace_add("write", lambda *_: self._schedule_probe())

        ctk.CTkButton(inner, text="粘贴", width=64, height=40,
                      corner_radius=MINIMAL["radius"],
                      fg_color=MINIMAL["bg"], hover_color=MINIMAL["hover"],
                      border_width=1, border_color=MINIMAL["border"],
                      text_color=MINIMAL["text"], font=MINIMAL["font_normal"],
                      command=self.paste_clipboard).pack(side="left")

        self.clear_btn = ctk.CTkButton(inner, text="✕ 清除", width=76, height=40,
                                       corner_radius=MINIMAL["radius"],
                                       fg_color=MINIMAL["bg"], hover_color=MINIMAL["hover"],
                                       border_width=1, border_color=MINIMAL["border"],
                                       text_color=MINIMAL["text_sub"], font=MINIMAL["font_normal"],
                                       command=self.clear_input)
        self.clear_btn.pack(side="left", padx=(MINIMAL["pad_s"], 0))

    def _build_work_info_row(self):
        """作品信息行：左侧识别结果（浅灰字），右侧 全选/清除 文字按钮"""
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=MINIMAL["pad_l"], pady=(MINIMAL["pad_s"], MINIMAL["pad_s"]))
        self.count_label = ctk.CTkLabel(row, text="", font=MINIMAL["font_small"],
                                        text_color=MINIMAL["text_sub"], anchor="w")
        self.count_label.pack(side="left")
        # 已选数量提示：「已选 n 张」
        self.sel_count_label = ctk.CTkLabel(row, text="", font=MINIMAL["font_small"],
                                            text_color=MINIMAL["text"], anchor="w")
        self.sel_count_label.pack(side="left", padx=(MINIMAL["pad_s"], 0))
        self.select_all_btn = self._text_button(row, "全选", self._select_all)
        self.select_all_btn.pack(side="right", padx=(MINIMAL["pad_s"], 0))
        self.clear_sel_btn = self._text_button(row, "清除选择", self._clear_selection)
        self.clear_sel_btn.pack(side="right", padx=(MINIMAL["pad_s"], 0))

    def _text_button(self, parent, text, cmd):
        """无边框文字小按钮（扁平）"""
        return ctk.CTkButton(parent, text=text, width=8 * len(text) + 16, height=26,
                             corner_radius=MINIMAL["radius"],
                             fg_color="transparent", hover_color=MINIMAL["hover"],
                             border_width=0, text_color=MINIMAL["text_sub"],
                             font=MINIMAL["font_small"], command=cmd)

    def _build_preview_panel(self):
        """预览网格区：浅灰卡片承载，内部可滚动"""
        self.preview_outer = ctk.CTkFrame(self, fg_color=MINIMAL["card"],
                                          corner_radius=MINIMAL["radius"])
        self.preview_outer.pack(fill="both", expand=True,
                                padx=MINIMAL["pad_l"], pady=(0, MINIMAL["pad_m"]))
        self.preview_canvas = tk.Canvas(self.preview_outer, bg=MINIMAL["card"],
                                        highlightthickness=0, bd=0)
        self.preview_canvas.pack(side="left", fill="both", expand=True,
                                 padx=MINIMAL["pad_s"], pady=MINIMAL["pad_s"])
        self.scrollbar = ctk.CTkScrollbar(self.preview_outer, command=self.preview_canvas.yview,
                                          button_color=MINIMAL["border"],
                                          fg_color=MINIMAL["card"])
        self.scrollbar.pack(side="right", fill="y", pady=MINIMAL["pad_s"])
        self.preview_canvas.configure(yscrollcommand=self.scrollbar.set)
        self.preview_inner = ctk.CTkFrame(self.preview_canvas, fg_color="transparent")
        self._canvas_win = self.preview_canvas.create_window((0, 0), window=self.preview_inner,
                                                             anchor="nw")
        # scrollregion 高度至少等于画布高度：内容不足一屏时禁用滚动，
        # 否则滚动分母为负会产生负偏移（内容下坠、顶部露白）
        self.preview_inner.bind(
            "<Configure>",
            lambda e: self.preview_canvas.configure(
                scrollregion=(0, 0, e.width,
                              max(e.height, self.preview_canvas.winfo_height()))))
        self.preview_canvas.bind("<Configure>",
                                 lambda e: self.preview_canvas.itemconfigure(
                                     self._canvas_win, width=e.width))
        # 仅当内容真的多于一屏时才响应滚轮
        def _on_wheel(e):
            region = self.preview_canvas.cget("scrollregion").split()
            if len(region) == 4 and int(region[3]) > self.preview_canvas.winfo_height():
                self.preview_canvas.yview_scroll(-1 * int(e.delta / 120), "units")
        self.preview_canvas.bind_all("<MouseWheel>", _on_wheel)
        self._show_preview_placeholder()

    def _show_preview_placeholder(self):
        for w in self.preview_inner.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.preview_inner,
                     text="粘贴作品链接后，这里会显示所有预览图",
                     font=MINIMAL["font_small"], justify="center",
                     text_color=MINIMAL["text_sub"]).pack(pady=48, padx=20)

    def _build_action_bar(self):
        """动作区：左「下载选中」白底细边框，右「下载全部」纯黑主按钮；下方细进度条"""
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=MINIMAL["pad_l"], pady=(0, MINIMAL["pad_s"]))

        self.progress = ctk.CTkProgressBar(bar, height=4, corner_radius=2,
                                           fg_color=MINIMAL["card"],
                                           progress_color=MINIMAL["accent"])
        self.progress.pack(side="bottom", fill="x")
        self.progress.set(0)

        self.selected_btn = ctk.CTkButton(
            bar, text="下载选中（0）", height=38, font=MINIMAL["font_normal"],
            corner_radius=MINIMAL["radius"],
            fg_color=MINIMAL["bg"], hover_color=MINIMAL["hover"],
            border_width=1, border_color=MINIMAL["border"],
            text_color=MINIMAL["text"], command=self.start_selected_download)
        self.selected_btn.pack(side="left", fill="x", expand=True)

        self.download_btn = ctk.CTkButton(
            bar, text="下载全部", height=38, font=MINIMAL["font_normal"],
            corner_radius=MINIMAL["radius"],
            fg_color=MINIMAL["accent"], hover_color=MINIMAL["accent_hover"],
            border_width=0, text_color="#FFFFFF",
            command=self.start_download)
        self.download_btn.pack(side="left", fill="x", expand=True,
                               padx=(MINIMAL["pad_s"], 0))

    def _build_settings_row(self):
        """设置行：小号浅灰，弱化存在感"""
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=MINIMAL["pad_l"], pady=(0, MINIMAL["pad_s"]))
        ctk.CTkLabel(row, text="保存到", font=MINIMAL["font_small"],
                     text_color=MINIMAL["text_sub"]).pack(side="left")
        self.dir_var = tk.StringVar(value=self.cfg["output_dir"])
        ctk.CTkEntry(row, textvariable=self.dir_var, font=MINIMAL["font_small"], height=28,
                     fg_color=MINIMAL["bg"], border_width=1,
                     border_color=MINIMAL["border"], corner_radius=MINIMAL["radius"],
                     text_color=MINIMAL["text"]).pack(side="left", fill="x",
                                                      expand=True, padx=MINIMAL["pad_s"])
        ctk.CTkButton(row, text="浏览", width=52, height=28,
                      corner_radius=MINIMAL["radius"], font=MINIMAL["font_small"],
                      fg_color=MINIMAL["bg"], hover_color=MINIMAL["hover"],
                      border_width=1, border_color=MINIMAL["border"],
                      text_color=MINIMAL["text"],
                      command=self.browse_dir).pack(side="left")
        ctk.CTkLabel(row, text="并发", font=MINIMAL["font_small"],
                     text_color=MINIMAL["text_sub"]).pack(side="left",
                                                          padx=(MINIMAL["pad_m"], MINIMAL["pad_s"]))
        self.workers_var = tk.IntVar(value=self.cfg["workers"])
        ctk.CTkOptionMenu(row, values=[str(i) for i in range(1, 9)], width=60, height=28,
                          font=MINIMAL["font_small"], corner_radius=MINIMAL["radius"],
                          fg_color=MINIMAL["bg"], button_color=MINIMAL["card"],
                          button_hover_color=MINIMAL["border"],
                          text_color=MINIMAL["text"],
                          variable=tk.StringVar(value=str(self.cfg["workers"])),
                          command=lambda v: self.workers_var.set(int(v))).pack(side="left")
        # Cookie 设置入口（用于 R-18 / 仅登录可见作品）
        self.cookie_btn = ctk.CTkButton(row, text="Cookie 设置", width=88, height=28,
                                        corner_radius=MINIMAL["radius"], font=MINIMAL["font_small"],
                                        fg_color=MINIMAL["bg"], hover_color=MINIMAL["hover"],
                                        border_width=1, border_color=MINIMAL["border"],
                                        text_color=MINIMAL["text"],
                                        command=self.open_cookie_dialog)
        self.cookie_btn.pack(side="left", padx=(MINIMAL["pad_s"], 0))

    def open_cookie_dialog(self):
        """Cookie 设置弹窗：粘贴、保存或清除登录 Cookie"""
        from tkinter import messagebox
        dlg = ctk.CTkToplevel(self)
        dlg.title("Cookie 设置")
        dlg.geometry("520x240")
        dlg.transient(self)
        dlg.grab_set()
        dlg.after(100, lambda: dlg.focus_force())
        dlg.configure(fg_color=MINIMAL["bg"])

        ctk.CTkLabel(dlg, text="登录 Cookie（可下载 R-18 / 仅登录可见作品）",
                     font=MINIMAL["font_normal"],
                     text_color=MINIMAL["text"]).pack(pady=(14, 2), padx=16, anchor="w")
        ctk.CTkLabel(dlg, text=f"保存位置：{cookie_path()}",
                     font=MINIMAL["font_small"],
                     text_color=MINIMAL["text_sub"]).pack(padx=16, anchor="w")

        box = ctk.CTkEntry(dlg, height=88, font=MINIMAL["font_small"],
                           fg_color=MINIMAL["bg"], border_width=1,
                           border_color=MINIMAL["border"], corner_radius=MINIMAL["radius"],
                           text_color=MINIMAL["text"])
        box.pack(fill="x", padx=16, pady=(8, 4))
        box.insert(0, __import__("app.core", fromlist=["load_cookie"]).load_cookie())

        def do_save():
            val = box.get().strip()
            if not val:
                messagebox.showwarning("提示", "请先粘贴 Cookie 内容。")
                return
            if save_cookie(val):
                dlg.destroy()
                messagebox.showinfo("已保存",
                                    f"Cookie 已保存到：\n{cookie_path()}\n\n重新识别作品即可生效。")
            else:
                messagebox.showerror("保存失败", "无法写入 Cookie 文件，请检查目录权限。")

        def do_clear():
            try:
                os.remove(cookie_path())
            except OSError:
                pass
            dlg.destroy()
            messagebox.showinfo("已清除", "Cookie 已删除。")

        bar = ctk.CTkFrame(dlg, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(6, 12))
        ctk.CTkButton(bar, text="保存", height=32, corner_radius=MINIMAL["radius"],
                      fg_color=MINIMAL["accent"], hover_color=MINIMAL["accent_hover"],
                      text_color="#FFFFFF", font=MINIMAL["font_normal"],
                      command=do_save).pack(side="right")
        ctk.CTkButton(bar, text="清除", height=32, corner_radius=MINIMAL["radius"],
                      fg_color=MINIMAL["bg"], hover_color=MINIMAL["hover"],
                      border_width=1, border_color=MINIMAL["border"],
                      text_color=MINIMAL["text"], font=MINIMAL["font_normal"],
                      command=do_clear).pack(side="right", padx=(0, 8))

        # 日志区（默认隐藏，保持画面干净）
        self.log_box = ctk.CTkTextbox(self, font=MINIMAL["font_small"], wrap="word",
                                      height=130, fg_color=MINIMAL["card"],
                                      corner_radius=MINIMAL["radius"],
                                      text_color=MINIMAL["text"])
        self.log_box.configure(state="disabled")

    def _build_status_bar(self):
        """底部状态栏：左状态浅灰小字，右「日志」文字开关"""
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", side="bottom", padx=MINIMAL["pad_m"], pady=(0, MINIMAL["pad_s"]))
        self.status_var = tk.StringVar(value="就绪")
        ctk.CTkLabel(bar, textvariable=self.status_var, anchor="w",
                     font=MINIMAL["font_small"],
                     text_color=MINIMAL["text_sub"]).pack(side="left")
        self.log_toggle_btn = self._text_button(bar, "显示日志", self._toggle_log)
        self.log_toggle_btn.pack(side="right")

    def _toggle_log(self):
        """日志区默认隐藏；状态栏固定在窗口底部，日志显示时排在它上方"""
        self._log_visible = not self._log_visible
        if self._log_visible:
            self.log_box.pack(fill="x", padx=MINIMAL["pad_l"], pady=(0, MINIMAL["pad_s"]))
            self.log_toggle_btn.configure(text="隐藏日志")
        else:
            self.log_box.pack_forget()
            self.log_toggle_btn.configure(text="显示日志")

    # ================= 交互 =================
    def log_write(self, text: str):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def gui_log_fn(self, m):
        """GUI 日志：显示到日志框，同时写入 logs 文件夹"""
        self.msg_queue.put(("log", m))
        write_log_file(m)

    def paste_clipboard(self):
        try:
            self.url_var.set(self.clipboard_get().strip())
        except tk.TclError:
            self.status_var.set("剪贴板中没有文本内容")

    def clear_input(self):
        """清空输入框：联动清除识别结果与预览区"""
        self.url_var.set("")

    # ---------- 链接预览：识别作品 + 加载预览图 ----------
    def _schedule_probe(self):
        """防抖：输入停顿 0.6s 后再请求接口"""
        if getattr(self, "_probe_after_id", None):
            self.after_cancel(self._probe_after_id)
        self._probe_after_id = self.after(600, self._probe_link)

    def _probe_link(self):
        target = self.url_var.get().strip()
        if not target or "pixiv.net" not in target and not target.isdigit():
            self.count_label.configure(text="")
            self._clear_preview()
            return
        if self.probe_worker and self.probe_worker.is_alive():
            return
        self.count_label.configure(text="正在识别作品信息…")
        self._loading_seq += 1
        seq = self._loading_seq
        self.probe_worker = threading.Thread(target=self._probe_work, args=(target, seq), daemon=True)
        self.probe_worker.start()

    def _probe_work(self, target, seq):
        try:
            illust_id = extract_illust_id(target)
            session = make_session()
            meta = get_work_meta(session, illust_id, log_fn=lambda m: None)
            type_name = {0: "插画", 1: "漫画", 2: "动图"}.get(meta["illust_type"], "作品")
            summary = f"《{meta['title']}》{type_name} · 共 {len(meta['pages'])} 张 · 点击图片选择"
            self.msg_queue.put(("meta", (seq, meta, summary)))
            for idx, page in enumerate(meta["pages"]):
                if seq != self._loading_seq:
                    return
                if not page["preview"]:
                    continue
                try:
                    resp = self._thumb_session.get(page["preview"], timeout=(5, 20))
                    resp.raise_for_status()
                    self.msg_queue.put(("thumb", (seq, idx, resp.content)))
                except Exception:
                    pass
        except PixivError as e:
            self.msg_queue.put(("probe", (seq, f"识别失败：{str(e).splitlines()[0]}")))
        except Exception:
            self.msg_queue.put(("probe", (seq, "识别失败：网络错误，稍后会自动重试")))

    def browse_dir(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(initialdir=self.dir_var.get() or os.path.expanduser("~"))
        if d:
            self.dir_var.set(d)

    # ---------- 预览图渲染与选择 ----------
    def _cancel_animations(self) -> None:
        """取消所有进行中的选中动画（换作品/清空前调用，防止回调打到已销毁的控件）"""
        for aid in self._anim_after.values():
            self.after_cancel(aid)
        self._anim_after.clear()

    def _clear_preview(self):
        self._cancel_animations()
        for w in self.preview_inner.winfo_children():
            w.destroy()
        self._thumb_refs.clear()
        self._thumb_labels.clear()
        self._thumb_cells.clear()
        self._thumb_base.clear()
        self._thumb_btns.clear()
        self._thumb_current.clear()
        self.page_selection.clear()
        self.work_meta = None
        self._update_selected_btn()
        self.preview_canvas.yview_moveto(0)   # 重置滚动，避免残留偏移
        self._show_preview_placeholder()

    def _render_meta(self, seq, meta, summary):
        if seq != self._loading_seq:
            return
        self.work_meta = meta
        self.page_selection.clear()
        self.count_label.configure(text=summary)
        self._cancel_animations()
        for w in self.preview_inner.winfo_children():
            w.destroy()
        self._thumb_refs.clear()
        self._thumb_labels.clear()
        self._thumb_cells.clear()
        self._thumb_base.clear()
        self._thumb_btns.clear()
        self._thumb_current.clear()
        self._update_selected_btn()
        self.preview_canvas.yview_moveto(0)   # 换作品时回到顶部

        cols = MINIMAL["thumb_columns"]
        size = MINIMAL["thumb_size"]
        for idx in range(len(meta["pages"])):
            r, c = divmod(idx, cols)
            cell = ctk.CTkFrame(self.preview_inner, width=size, height=size + 22,
                                corner_radius=MINIMAL["radius"],
                                fg_color=MINIMAL["card"], border_width=0)
            cell.grid(row=r, column=c, padx=MINIMAL["pad_s"] // 2, pady=MINIMAL["pad_s"] // 2)
            cell.grid_propagate(False)
            cell.pack_propagate(False)
            ph = ctk.CTkLabel(cell, text=str(idx), font=MINIMAL["font_small"],
                              text_color=MINIMAL["text_sub"])
            ph.place(relx=0.5, rely=0.5, anchor="center")
            self._thumb_labels[idx] = ph
            self._thumb_cells[idx] = cell

    @staticmethod
    def _img_cover(img: Image.Image, w: int, h: int) -> Image.Image:
        """等比裁剪填满 w×h（cover 效果）：竖长图偏上裁剪（保住头部），横图居中"""
        scale = max(w / img.width, h / img.height)
        nw, nh = max(1, round(img.width * scale)), max(1, round(img.height * scale))
        img = img.resize((nw, nh), Image.LANCZOS)
        left = (nw - w) // 2
        if img.height > img.width * 1.15:   # 竖长图：裁剪窗口向上偏（顶部内容更重要）
            top = int((nh - h) * 0.18)
        else:
            top = (nh - h) // 2
        return img.crop((left, top, left + w, top + h))

    @staticmethod
    def _zoom(img: Image.Image, factor: float) -> Image.Image:
        """中心裁剪再放回原尺寸，实现放大 factor 倍的视觉效果"""
        w, h = img.size
        nw, nh = max(1, int(w / factor)), max(1, int(h / factor))
        left, top = (w - nw) // 2, (h - nh) // 2
        return img.crop((left, top, left + nw, top + nh)).resize((w, h), Image.LANCZOS)

    @staticmethod
    def _compose_selected(base: Image.Image, t: float) -> Image.Image:
        """
        按选中程度 t(0~1) 合成选中态（全部画进像素，2x 分辨率保证清晰）:
          - 白色 20% 透明度遮罩
          - 右上角白色对勾圆形角标（直径 18px 逻辑值）
        """
        w, h = base.size
        S = 2
        a = int(255 * t)
        if a <= 0:
            return base.convert("RGB")
        layers = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layers)
        d.rectangle([0, 0, w - 1, h - 1], fill=(255, 255, 255, int(51 * t)))   # 20% 遮罩
        # 角标：直径 18px 逻辑 = 36px @2x
        r = 9 * S
        cx, cy = w - r - 6 * S, r + 6 * S
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, a))
        k = r * 0.9   # 对勾大小
        d.line([(cx - k * 0.45, cy + k * 0.05), (cx - k * 0.1, cy + k * 0.4),
                (cx + k * 0.5, cy - k * 0.35)], fill=(26, 26, 26, a), width=2 * S)
        return Image.alpha_composite(base.convert("RGBA"), layers).convert("RGB")

    def _show_img(self, idx, photo) -> None:
        """切换某格显示的图片并持有引用（防 GC）"""
        btn = self._thumb_btns.get(idx)
        if btn is not None and photo is not None:
            self._thumb_current[idx] = photo
            btn.configure(image=photo)

    def _on_hover(self, idx, enter: bool) -> None:
        """悬停：未选中时切换到 1.02x 放大版"""
        if idx in self.page_selection:
            return
        key = f"{idx}_hover" if enter else idx
        self._show_img(idx, self._thumb_refs.get(key))

    def _animate_selection(self, idx, to_selected: bool) -> None:
        """选中/取消的 0.2s ease-out 淡入淡出（4 帧）"""
        base = self._thumb_base.get(idx)
        if base is None:
            return
        aid = self._anim_after.pop(idx, None)
        if aid:
            self.after_cancel(aid)
        s = MINIMAL["thumb_size"]
        # ease-out：先快后慢
        steps = [0.35, 0.62, 0.82, 1.0] if to_selected else [0.65, 0.38, 0.18, 0.0]

        def run(i=0):
            t = steps[i]
            photo = ctk.CTkImage(light_image=self._compose_selected(base, t), size=(s, s))
            self._show_img(idx, photo)
            if i + 1 < len(steps):
                self._anim_after[idx] = self.after(MINIMAL["anim_ms"], lambda: run(i + 1))
            else:
                self._anim_after.pop(idx, None)   # 动画结束，清理任务 id
                if t == 0:
                    self._show_img(idx, self._thumb_refs.get(idx))   # 结束回到常态原图

        run()

    def _render_thumb(self, seq, idx, data: bytes):
        if seq != self._loading_seq or self.work_meta is None:
            return
        cell = self._thumb_cells.get(idx)
        if cell is None:
            return
        try:
            img = Image.open(io.BytesIO(data))
            s = MINIMAL["thumb_size"]
            base = self._img_cover(img, s * 2, s * 2)          # 2x 分辨率，高分屏清晰
            hover = self._zoom(base, 1.02)                      # 悬停放大版
            photo = ctk.CTkImage(light_image=base, size=(s, s))
            photo_hover = ctk.CTkImage(light_image=hover, size=(s, s))
        except Exception:
            return
        self._thumb_refs[idx] = photo
        self._thumb_refs[f"{idx}_hover"] = photo_hover
        self._thumb_base[idx] = base
        for w in cell.winfo_children():
            w.destroy()
        # 图片铺满整个格子，右下角叠页码小圆点
        btn = ctk.CTkLabel(cell, image=photo, text="", cursor="hand2",
                           fg_color="transparent", corner_radius=MINIMAL["radius"])
        btn.place(relwidth=1.0, relheight=1.0)
        self._thumb_btns[idx] = btn
        self._thumb_current[idx] = photo
        num = ctk.CTkLabel(cell, text=str(idx), width=24, height=18,
                           corner_radius=9, font=MINIMAL["font_small"],
                           fg_color=MINIMAL["bg"], text_color=MINIMAL["text_sub"])
        num.place(relx=1.0, rely=1.0, x=-4, y=-4, anchor="se")
        btn.bind("<Button-1>", lambda e, i=idx: self._toggle_select(i))
        num.bind("<Button-1>", lambda e, i=idx: self._toggle_select(i))
        btn.bind("<Enter>", lambda e, i=idx: self._on_hover(i, True))
        btn.bind("<Leave>", lambda e, i=idx: self._on_hover(i, False))
        if idx in self.page_selection:
            self._show_img(idx, ctk.CTkImage(
                light_image=self._compose_selected(base, 1.0), size=(s, s)))

    def _toggle_select(self, idx):
        if self.work_meta is None:
            return
        if idx in self.page_selection:
            self.page_selection.discard(idx)
            self._mark_selected(idx, False)
        else:
            self.page_selection.add(idx)
            self._mark_selected(idx, True)
        self._update_selected_btn()

    def _select_all(self):
        if self.work_meta is None:
            return
        self.page_selection = set(range(len(self.work_meta["pages"])))
        for idx in self.page_selection:
            self._mark_selected(idx, True)
        self._update_selected_btn()

    def _clear_selection(self):
        for idx in list(self.page_selection):
            self._mark_selected(idx, False)
        self.page_selection.clear()
        self._update_selected_btn()

    def _mark_selected(self, idx, selected: bool):
        """选中/取消：0.2s ease-out 淡入淡出边框+遮罩+角标"""
        if self._thumb_btns.get(idx) is None:
            return
        self._animate_selection(idx, selected)

    def _update_selected_btn(self):
        n = len(self.page_selection)
        self.selected_btn.configure(text=f"下载选中（{n}）")
        self.sel_count_label.configure(text=f"已选 {n} 张" if n else "")

    # ---------- 下载 ----------
    def _set_downloading(self, busy: bool):
        state = "disabled" if busy else "normal"
        self.download_btn.configure(state=state)
        self.selected_btn.configure(state=state)

    def start_selected_download(self):
        if self.worker and self.worker.is_alive():
            return
        if self.work_meta is None:
            self.status_var.set("请先输入链接，等预览图加载")
            return
        if not self.page_selection:
            self.status_var.set("请先点击预览图选中至少一张")
            return
        out_dir = self.dir_var.get().strip()
        workers = max(1, int(self.workers_var.get() or 3))
        meta = self.work_meta
        indexes = sorted(self.page_selection)

        self._set_downloading(True)
        self.progress.set(0)
        self.status_var.set(f"正在下载选中的 {len(indexes)} 张…")
        self.log_write(f"下载选中：{meta['id']} 第 {indexes} 页\n")

        def job():
            try:
                paths = download_selected(
                    meta, indexes, out_dir, workers,
                    log_fn=self.gui_log_fn,
                    progress_cb=lambda d, t: self.msg_queue.put(("progress", (d, t))))
                self.msg_queue.put(("done_sel", paths))
            except PixivError as e:
                self.msg_queue.put(("error", str(e)))
            except Exception as e:
                self.msg_queue.put(("error", f"未知错误：{type(e).__name__}: {e}"))

        self.worker = threading.Thread(target=job, daemon=True)
        self.worker.start()

    def start_download(self):
        if self.worker and self.worker.is_alive():
            return
        target = self.url_var.get().strip()
        if not target:
            self.status_var.set("请先输入作品链接或 ID")
            return
        out_dir = self.dir_var.get().strip()
        workers = max(1, int(self.workers_var.get() or 3))

        self._set_downloading(True)
        self.progress.set(0)
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.status_var.set("正在下载…")
        self.log_write(f"输入：{target}\n")

        self.worker = threading.Thread(target=self._work, args=(target, out_dir, workers), daemon=True)
        self.worker.start()

    def _work(self, target, out_dir, workers):
        try:
            path = run_download(target, out_dir, workers,
                                log_fn=self.gui_log_fn,
                                progress_cb=lambda d, t: self.msg_queue.put(("progress", (d, t))))
            self.msg_queue.put(("done", path))
        except PixivError as e:
            self.msg_queue.put(("error", str(e)))
        except Exception as e:
            self.msg_queue.put(("error", f"未知错误：{type(e).__name__}: {e}"))

    # ---------- 消息泵 ----------
    def _poll_queue(self):
        try:
            while True:
                kind, val = self.msg_queue.get_nowait()
                if kind == "log":
                    self.log_write(val + "\n")
                elif kind == "probe":
                    seq, text = val
                    if seq == self._loading_seq and self.url_var.get().strip():
                        self.count_label.configure(text=text)
                        if "识别失败" in text:
                            self._clear_preview()
                elif kind == "meta":
                    self._render_meta(*val)
                elif kind == "thumb":
                    self._render_thumb(*val)
                elif kind == "progress":
                    done, total = val
                    self.progress.set(done / total if total else 0)
                    self.status_var.set(f"进度 {done}/{total}")
                elif kind == "done":
                    self.progress.set(1)
                    self._set_downloading(False)
                    self.status_var.set(f"完成：{os.path.basename(val)}")
                    self.log_write(f"完成：{val}\n")
                    self._save_settings()
                    # run_download 现在返回作品文件夹，直接打开它
                    target = val if os.path.isdir(val) else os.path.dirname(val)
                    if messagebox.askyesno("下载完成", f"已保存到：\n{val}\n\n是否打开所在文件夹？"):
                        os.startfile(target)
                elif kind == "done_sel":
                    self.progress.set(1)
                    self._set_downloading(False)
                    folder = os.path.dirname(val[0]) if val else ""
                    self.status_var.set(f"已下载 {len(val)} 张选中图片")
                    self.log_write(f"选中下载完成，共 {len(val)} 张\n")
                    self._save_settings()
                    if folder and messagebox.askyesno("下载完成",
                                                      f"已下载 {len(val)} 张到：\n{folder}\n\n是否打开所在文件夹？"):
                        os.startfile(folder)
                elif kind == "error":
                    self._set_downloading(False)
                    self.status_var.set("失败")
                    self.log_write(f"错误：{val}\n")
                    messagebox.showerror("下载失败", val)
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    # ---------- 配置 ----------
    def _save_settings(self):
        self.cfg.update({
            "output_dir": self.dir_var.get().strip() or self.cfg["output_dir"],
            "workers": max(1, int(self.workers_var.get() or 3)),
        })
        save_config(self.cfg)

    def _on_close(self):
        self._save_settings()
        self.destroy()


def run():
    App().mainloop()
