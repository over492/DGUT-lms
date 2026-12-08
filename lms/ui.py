"""Tkinter 界面：登录窗 + 主窗（课程 / 作业截止时间）。"""
from __future__ import annotations

import csv
import datetime as dt
import html as html_lib
import json
import queue
import re
import threading
import time
import tkinter as tk
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from tkinter import filedialog, ttk

from . import api, auth, config, secret
from . import theme as th
from .theme import (
    ACCENT, BG, FONT, FONT_B, FONT_S, FONT_T, INK, LINE, MUTED, OK,
    PANEL, PANEL_ALT, WARN,
)

TAG_COLOR = {
    "overdue": "#9d2f21",
    "today": ACCENT,
    "soon": WARN,
    "normal": INK,
    "done": MUTED,
}


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.token = ""
        self.username = ""
        self.courses: list[dict] = []
        self.rows: list[dict] = []
        self.loading = False
        self.login_dialog: LoginDialog | None = None
        self._last_update = ""
        self._requests = 0
        self._relogin_attempts = 0
        self.user_id = 0
        self._queue: queue.Queue = queue.Queue()

        self._build()
        self.root.withdraw()
        self._watch_memory()
        self._drain()

        cfg = config.load()
        self.username = cfg.get("username", "")
        self.account_label.configure(text=("已登录 · %s" % self.username) if self.username else "")
        token = cfg.get("token", "")
        if token:
            self.token = token
            self.root.deiconify()
            self.refresh()
        else:
            self.open_login(autologin=True)

    # ------------------------------------------------------------------ UI
    def _build(self):
        root = self.root
        root.title("DGUT · 作业助手")
        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
        root.geometry(
            "%dx%d" % (min(1180, max(900, screen_w - 60)), min(720, max(520, screen_h - 110)))
        )
        root.minsize(900, 520)
        root.configure(bg=BG)

        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", side="top")
        inner = tk.Frame(head, bg=BG)
        inner.pack(fill="x", padx=18, pady=(12, 10))
        tk.Label(inner, text="DGUT · 作业助手", font=FONT_T, bg=BG, fg=INK).pack(side="left")
        tk.Label(inner, text="东莞理工学院 LMS", font=FONT_S, bg=BG, fg=MUTED).pack(
            side="left", padx=(10, 0), pady=(8, 0)
        )

        self.btn_logout = th.flat_button(inner, "注销", self.logout, pady=3)
        self.btn_logout.pack(side="right")
        self.btn_export = th.flat_button(inner, "导出 CSV", self.export_csv, pady=3)
        self.btn_export.pack(side="right", padx=(0, 6))
        self.btn_refresh = th.flat_button(inner, "刷新", self.refresh, pady=3)
        self.btn_refresh.pack(side="right", padx=(0, 6))
        self.btn_list = th.flat_button(inner, "课程列表", self.open_course_list, pady=3)
        self.btn_list.pack(side="right", padx=(0, 6))
        self.account_label = tk.Label(inner, text="", font=FONT_S, bg=BG, fg=MUTED)
        self.account_label.pack(side="right", padx=(0, 14), pady=(6, 0))

        tk.Frame(root, bg=LINE, height=1).pack(fill="x")

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=(14, 0))

        left = tk.Frame(body, bg=BG, width=186)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        tk.Label(left, text="课程", font=FONT_B, bg=BG, fg=MUTED).pack(anchor="w")
        self.course_box = tk.Listbox(
            left, font=FONT, bg=PANEL, fg=INK, bd=0, relief="flat",
            highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE,
            activestyle="none", selectbackground="#d8cdb8", selectforeground=INK,
            exportselection=False,
        )
        self.course_box.pack(fill="both", expand=True, pady=(8, 0))
        self.course_box.bind("<<ListboxSelect>>", lambda _e: self._render_rows())

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(14, 0))

        bar = tk.Frame(right, bg=BG)
        bar.pack(fill="x")
        self.var_pending = tk.BooleanVar(value=False)
        tk.Checkbutton(
            bar, text="只看待办", variable=self.var_pending, command=self._render_rows,
            font=FONT_S, bg=BG, fg=INK, activebackground=BG, activeforeground=INK,
            selectcolor=PANEL, bd=0, highlightthickness=0, cursor="hand2",
        ).pack(side="left")
        self.var_ended = tk.BooleanVar(value=False)
        tk.Checkbutton(
            bar, text="含已结课", variable=self.var_ended, command=self.refresh,
            font=FONT_S, bg=BG, fg=MUTED, activebackground=BG, activeforeground=INK,
            selectcolor=PANEL, bd=0, highlightthickness=0, cursor="hand2",
        ).pack(side="left", padx=(12, 0))
        self.stat_label = tk.Label(bar, text="", font=FONT_S, bg=BG, fg=MUTED)
        self.stat_label.pack(side="right")

        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "LMS.Treeview", background=PANEL, fieldbackground=PANEL, foreground=INK,
            rowheight=27, borderwidth=0, font=FONT,
        )
        style.configure(
            "LMS.Treeview.Heading", background=BG, foreground=MUTED, relief="flat",
            borderwidth=0, font=FONT_B, padding=(2, 6),
        )
        style.map("LMS.Treeview.Heading", background=[("active", PANEL_ALT)])
        style.map(
            "LMS.Treeview",
            background=[("selected", "#d8cdb8")],
            foreground=[("selected", INK)],
        )
        style.layout("LMS.Treeview", [("LMS.Treeview.treearea", {"sticky": "nswe"})])

        wrap = tk.Frame(right, bg=LINE)
        wrap.pack(fill="both", expand=True, pady=(8, 0))
        wrap.configure(highlightthickness=1, highlightbackground=LINE)
        columns = ("submit", "peer", "left", "course", "title", "score", "state", "teacher")
        titles = ("提交截止", "互评截止", "剩余", "课程", "作业", "得分", "状态", "发布")
        widths = (112, 112, 52, 168, 176, 46, 52, 46)
        self.tree = ttk.Treeview(
            wrap, columns=columns, show="headings", style="LMS.Treeview", selectmode="browse"
        )
        for name, title, width in zip(columns, titles, widths):
            self.tree.heading(name, text=title, anchor="w")
            self.tree.column(name, width=width, anchor="w", stretch=(name == "title"))
        for tag, color in TAG_COLOR.items():
            self.tree.tag_configure(tag, foreground=color)
        scroll = tk.Scrollbar(wrap, command=self.tree.yview, width=12, bd=0,
                              relief="flat", troughcolor=PANEL, bg=PANEL_ALT)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self._open_selected)

        foot = tk.Frame(root, bg=BG)
        foot.pack(fill="x", side="bottom")
        tk.Frame(foot, bg=LINE, height=1).pack(fill="x")
        line = tk.Frame(foot, bg=BG)
        line.pack(fill="x", padx=18, pady=6)
        self.status = tk.Label(line, text="就绪", font=FONT_S, bg=BG, fg=MUTED)
        self.status.pack(side="left")
        self.mem_label = tk.Label(line, text="", font=FONT_S, bg=BG, fg=MUTED)
        self.mem_label.pack(side="right")

    # --------------------------------------------------------------- 登录
    def open_login(self, message: str = "", autologin: bool = False):
        self.token = ""
        cfg = config.load()
        cfg.pop("token", None)
        try:
            config.save(cfg)
        except OSError:
            pass
        self.account_label.configure(text="")
        self.root.withdraw()
        if self.login_dialog is not None and self.login_dialog.winfo_exists():
            self.login_dialog.lift()
            return
        self.login_dialog = LoginDialog(self, message, autologin=autologin)

    def on_login(self, token: str, username: str, remember: bool = False,
                 password: str = ""):
        self.token = token
        self.username = username
        self.user_id = 0
        self.account_label.configure(text=("已登录 · %s" % username) if username else "")
        cfg = config.load()
        cfg["username"] = username
        cfg["token"] = token
        cfg["saved_at"] = dt.datetime.now().isoformat(timespec="seconds")
        if remember and password:
            cfg["remember"] = True
            cfg["secret"] = secret.protect(password)
        else:
            cfg.pop("remember", None)
            cfg.pop("secret", None)
        try:
            config.save(cfg)
        except OSError:
            pass
        self.root.deiconify()
        self.refresh()

    def logout(self):
        # 只清登录令牌，保留「记住账号密码」
        cfg = config.load()
        cfg.pop("token", None)
        try:
            config.save(cfg)
        except OSError:
            pass
        self.username = cfg.get("username", "")
        self.courses = []
        self.rows = []
        self.course_box.delete(0, "end")
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.stat_label.configure(text="")
        self.open_login()

    # --------------------------------------------------------------- 数据
    def refresh(self):
        if not self.token:
            self.open_login()
            return
        if self.loading:
            return
        self.loading = True
        self.btn_refresh.configure(state="disabled")
        self.set_status("正在拉取课程…")
        include_ended = bool(self.var_ended.get())
        threading.Thread(
            target=self._load_worker, args=(include_ended,), daemon=True
        ).start()

    def _load_worker(self, include_ended: bool):
        started = time.time()
        client = api.Client(self.token)
        try:
            courses = api.fetch_courses(client, include_ended=include_ended)
            rows: list[dict] = []
            errors = 0
            with ThreadPoolExecutor(max_workers=6) as pool:
                futures = {
                    pool.submit(api.fetch_homeworks, client, int(c["id"])): c
                    for c in courses
                }
                for future in as_completed(futures):
                    course = futures[future]
                    try:
                        items = future.result()
                    except api.TokenExpired:
                        raise
                    except Exception:
                        errors += 1
                        continue
                    for hw in items:
                        rows.append(self._make_row(course, hw))
            elapsed = time.time() - started
            self._ui_call(lambda: self._apply(courses, rows, elapsed, errors, client.requests))
        except api.TokenExpired:
            self._ui_call(self._on_token_expired)
        except Exception as exc:
            self._ui_call(lambda e=exc: self._fail_load(str(e)))

    def _make_row(self, course: dict, hw: dict) -> dict:
        submit_due = th.from_ms(hw.get("endTime")) or th.from_ms(hw.get("startTime"))
        peer_due = th.from_ms(hw.get("peerReviewTime"))
        state = int(hw.get("state") if hw.get("state") is not None else -1)
        # 互评阶段（待互评/互评中）真正卡人的是互评截止，其余看提交截止
        action_due = peer_due if (state in (1, 2) and peer_due) else submit_due
        left_text, level = th.human_left(action_due)
        if state in (3, 4):
            level = "done"
        return {
            "submit_due": submit_due,
            "peer_due": peer_due,
            "action_due": action_due,
            "left": left_text,
            "level": level,
            "course": course.get("name", ""),
            "course_id": int(course["id"]),
            "title": hw.get("homeworkTitle") or "（未命名作业）",
            "state": api.HW_STATE.get(state, "-"),
            "state_code": state,
            "score": hw.get("score"),
            "teacher": hw.get("publisher") or "",
            "type": hw.get("type"),
            "id": hw.get("id"),
        }

    def _apply(self, courses, rows, elapsed, errors, requests):
        self.loading = False
        self._relogin_attempts = 0
        self.btn_refresh.configure(state="normal")
        self.courses = sorted(courses, key=lambda c: c.get("name", ""))
        self.rows = rows
        self._requests += requests
        self._last_update = dt.datetime.now().strftime("%H:%M:%S")
        self._render_courses()
        self._render_rows()
        note = "拉取完成 %.1fs · %d 次请求" % (elapsed, requests)
        if errors:
            note += " · %d 门课程失败" % errors
        self.set_status(note)

    def _fail_load(self, message: str):
        self.loading = False
        self.btn_refresh.configure(state="normal")
        self.set_status(message)
        if "失效" in message or "登录" in message:
            self.open_login(message)
        else:
            self._toast(message)

    # ------------------------------------------------------- 令牌失效自愈
    def _saved_credentials(self) -> tuple[str, str]:
        cfg = config.load()
        if not (cfg.get("remember") and cfg.get("secret")):
            return "", ""
        user = (cfg.get("username") or "").strip()
        pwd = secret.unprotect(cfg.get("secret", ""))
        return (user, pwd) if user and pwd else ("", "")

    def _auto_relogin(self) -> str:
        """用记住的账号密码静默换一个新令牌；失败返回空串。"""
        user, pwd = self._saved_credentials()
        if not user:
            return ""
        try:
            token = auth.login_with_password(user, pwd)
        except Exception:
            return ""
        self.token = token
        cfg = config.load()
        cfg["token"] = token
        cfg["saved_at"] = dt.datetime.now().isoformat(timespec="seconds")
        try:
            config.save(cfg)
        except OSError:
            pass
        return token

    def ensure_user_id(self, token: str) -> int:
        """作业门户需要平台 userid，取一次缓存起来。"""
        if not self.user_id:
            self.user_id = api.fetch_user_id(token)
        return self.user_id

    def _on_token_expired(self):
        """令牌过期：有记住的密码就自己续，没有才弹登录窗。"""
        self.loading = False
        self.btn_refresh.configure(state="normal")
        if not self._saved_credentials()[0]:
            self.open_login("登录状态已失效，请重新登录")
            return
        if self._relogin_attempts >= 2:
            self.open_login("自动重新登录失败，请手动登录")
            return
        self._relogin_attempts += 1
        self.set_status("登录已过期，正在自动重新登录…")

        def worker():
            token = self._auto_relogin()
            if token:
                self._ui_call(lambda: self.set_status("已自动重新登录"))
                self._ui_call(self.refresh)
            else:
                self._ui_call(lambda: self.open_login("自动重新登录失败，请手动登录"))

        threading.Thread(target=worker, daemon=True).start()

    def _render_courses(self):
        self.course_box.delete(0, "end")
        self.course_box.insert("end", "全部课程（%d）" % len(self.courses))
        for course in self.courses:
            name = course.get("name", "未命名")
            self.course_box.insert("end", name if len(name) <= 13 else name[:12] + "…")
        self.course_box.selection_clear(0, "end")
        self.course_box.selection_set(0)

    def _selected_course(self):
        sel = self.course_box.curselection()
        if not sel or sel[0] == 0:
            return None
        index = sel[0] - 1
        if 0 <= index < len(self.courses):
            return self.courses[index]
        return None

    def _render_rows(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        course = self._selected_course()
        course_id = int(course["id"]) if course else None
        only_pending = self.var_pending.get()

        data = [r for r in self.rows if course_id is None or r["course_id"] == course_id]
        if only_pending:
            data = [r for r in data if r["state_code"] not in (3, 4)]
        data.sort(key=lambda r: (r["action_due"] is None, r["action_due"] or dt.datetime.max))
        now = dt.datetime.now()
        for row in data:
            left_text, level = th.human_left(row["action_due"], now)
            if row["state_code"] in (3, 4):
                level = "done"
            self.tree.insert(
                "", "end",
                values=(
                    row["submit_due"].strftime("%Y-%m-%d %H:%M") if row["submit_due"] else "不限时",
                    row["peer_due"].strftime("%Y-%m-%d %H:%M") if row["peer_due"] else "-",
                    left_text if level != "done" else "-",
                    row["course"],
                    row["title"],
                    _num(row["score"]) if row["score"] is not None else "-",
                    row["state"],
                    row["teacher"],
                ),
                tags=(level,),
            )
        pending = len([r for r in data if r["state_code"] not in (3, 4)])
        overdue = len([r for r in data if r["level"] == "overdue" and r["state_code"] not in (3, 4)])
        peer = len([r for r in data if r["peer_due"]])
        scored = len([r for r in data if r["score"] is not None])
        text = "%d 项 · 待办 %d · 已逾期 %d" % (len(data), pending, overdue)
        if scored:
            text += " · 已出分 %d" % scored
        if peer:
            text += " · 含互评 %d" % peer
        self.stat_label.configure(text=text)

    # --------------------------------------------------------------- 交互
    def _open_selected(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        values = self.tree.item(sel[0], "values")
        if not values:
            return
        target = None
        for row in self.rows:
            if row["course"] == values[3] and row["title"] == values[4]:
                target = row
                break
        if not target:
            return
        HomeworkDialog(self, target)

    def _token_for_open(self) -> str:
        """打开浏览器前拿一个可用令牌：优先用当前的，过期就静默续期。"""
        token = self.token
        if token:
            try:
                if api.verify_token(token, strict=True):
                    return token
            except api.LmsError:
                return token  # 只是没网，照常打开
        return self._auto_relogin()

    def open_course_list(self):
        self.set_status("正在确认登录状态…")
        threading.Thread(target=self._open_list_worker, daemon=True).start()

    def _open_list_worker(self):
        token = self._token_for_open()
        if not token:
            self._ui_call(lambda: self.open_login("登录已过期，请重新登录后再打开课程列表"))
            return
        self._ui_call(lambda: webbrowser.open(api.list_url(token)))
        self._ui_call(lambda: self.set_status("已在浏览器打开课程列表"))

    def _open_worker(self, course_id: int):
        """打开课程前先确认令牌有效，过期就用记住的密码续一个再打开。"""
        old_token = self.token
        token = self._token_for_open()
        renewed = bool(token) and token != old_token
        if not token:
            self._ui_call(lambda: self.open_login("登录已过期，请重新登录后再打开课程"))
            return
        url = api.course_url(course_id, token)
        self._ui_call(lambda: webbrowser.open(url))
        if renewed:
            self._ui_call(lambda: self.set_status("登录已过期，已自动重新登录并打开课程"))
            self._ui_call(self.refresh)
        else:
            self._ui_call(lambda: self.set_status("已在浏览器打开课程"))

    def export_csv(self):
        if not self.rows:
            self._toast("还没有数据可导出")
            return
        default = "作业截止时间_%s.csv" % dt.datetime.now().strftime("%Y%m%d")
        path = filedialog.asksaveasfilename(
            title="导出作业清单", defaultextension=".csv",
            initialfile=default, filetypes=[("CSV 文件", "*.csv")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fp:
                writer = csv.writer(fp)
                writer.writerow(["提交截止", "互评截止", "剩余", "课程", "作业", "得分", "状态", "发布教师"])
                for row in sorted(
                    self.rows,
                    key=lambda r: (r["action_due"] is None, r["action_due"] or dt.datetime.max),
                ):
                    writer.writerow([
                        row["submit_due"].strftime("%Y-%m-%d %H:%M") if row["submit_due"] else "不限时",
                        row["peer_due"].strftime("%Y-%m-%d %H:%M") if row["peer_due"] else "",
                        row["left"], row["course"], row["title"],
                        "" if row["score"] is None else row["score"],
                        row["state"], row["teacher"],
                    ])
            self.status.configure(text="已导出：%s" % path)
        except OSError as exc:
            self._toast("导出失败：%s" % exc)

    def set_status(self, text: str):
        suffix = (" · 更新于 " + self._last_update) if self._last_update and "更新" not in text else ""
        self.status.configure(text=text + suffix)

    def _toast(self, message: str):
        from tkinter import messagebox

        messagebox.showinfo("提示", message, parent=self.root)

    def _ui_call(self, fn):
        """工作线程把回调丢进队列，由主线程统一执行（Tk 只在主线程动）。"""
        self._queue.put(fn)

    def _drain(self):
        while True:
            try:
                fn = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                traceback.print_exc()
        self.root.after(80, self._drain)

    def _watch_memory(self):
        mb = th.rss_mb()
        self.mem_label.configure(
            text="内存 %.0f MB · 请求 %d" % (mb, self._requests)
        )
        self.root.after(3000, self._watch_memory)


class LoginDialog(tk.Toplevel):
    def __init__(self, app: App, message: str = "", autologin: bool = False):
        super().__init__(app.root)
        self.app = app
        self.busy = False
        self.title("登录 · 东莞理工学院 LMS")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self._build(message)
        self._center(430, 486)
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        self.after(300, lambda: self.winfo_exists() and self.attributes("-topmost", False))
        self.grab_set()
        self.focus_force()
        if autologin and self.var_user.get().strip() and self.var_pwd.get():
            self.after(400, self._login_password)

    def _center(self, width: int, height: int):
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = (sw - width) // 2
        y = (sh - height) // 3
        self.geometry("%dx%d+%d+%d" % (width, height, x, y))

    def _build(self, message: str):
        pad = tk.Frame(self, bg=BG)
        pad.pack(fill="both", expand=True, padx=22, pady=20)

        tk.Label(pad, text="DGUT · 作业助手", font=FONT_T, bg=BG, fg=INK).pack(anchor="w")
        tk.Label(
            pad, text="东莞理工学院 LMS · 课程作业截止时间", font=FONT_S, bg=BG, fg=MUTED
        ).pack(anchor="w", pady=(2, 0))
        tk.Frame(pad, bg=LINE, height=1).pack(fill="x", pady=(12, 14))

        cfg = config.load()
        remembered = bool(cfg.get("remember"))
        saved_pwd = secret.unprotect(cfg.get("secret", "")) if remembered else ""

        tk.Label(pad, text="学号 / 工号", font=FONT_S, bg=BG, fg=MUTED).pack(anchor="w")
        self.var_user = tk.StringVar(value=self.app.username)
        entry_user = self._entry(pad, self.var_user)
        entry_user.pack(fill="x", pady=(4, 10), ipady=5)

        tk.Label(pad, text="密码", font=FONT_S, bg=BG, fg=MUTED).pack(anchor="w")
        self.var_pwd = tk.StringVar(value=saved_pwd)
        entry_pwd = self._entry(pad, self.var_pwd, show="●")
        entry_pwd.pack(fill="x", pady=(4, 8), ipady=5)

        self.var_remember = tk.BooleanVar(value=remembered)
        tk.Checkbutton(
            pad, text="记住账号密码（仅本机有效）", variable=self.var_remember,
            font=FONT_S, bg=BG, fg=MUTED, activebackground=BG, activeforeground=INK,
            selectcolor=PANEL, bd=0, highlightthickness=0, cursor="hand2",
        ).pack(anchor="w", pady=(0, 10))

        self.btn_login = th.flat_button(
            pad, "登 录", self._login_password, bg="#ddd3c0", pady=6, font=FONT_B
        )
        self.btn_login.pack(fill="x")

        row = tk.Frame(pad, bg=BG)
        row.pack(fill="x", pady=(14, 8))
        tk.Frame(row, bg=LINE, height=1).pack(side="left", fill="x", expand=True)
        tk.Label(row, text="  或  ", font=FONT_S, bg=BG, fg=MUTED).pack(side="left")
        tk.Frame(row, bg=LINE, height=1).pack(side="left", fill="x", expand=True)

        self.btn_web = th.flat_button(
            pad, "打开认证页登录（需验证码时用）", self._login_web, pady=5
        )
        self.btn_web.pack(fill="x")
        tk.Label(
            pad, text="账号密码登录被要求验证码时，走这条路：在弹出的窗口里登录，"
                      "成功后窗口自动关闭。",
            font=FONT_S, bg=BG, fg=MUTED, wraplength=380, justify="left",
        ).pack(anchor="w", pady=(4, 0))

        self.status = tk.Label(
            pad, text=message or "需要连接校园网或学校 VPN。", font=FONT_S,
            bg=BG, fg=ACCENT if message else MUTED, wraplength=380, justify="left",
        )
        self.status.pack(anchor="w", pady=(14, 0))

        entry_user.bind("<Return>", lambda _e: entry_pwd.focus_set())
        entry_pwd.bind("<Return>", lambda _e: self._login_password())
        self.after(120, entry_user.focus_set)

    def _entry(self, parent, var, show=None):
        entry = tk.Entry(
            parent, textvariable=var, font=FONT, bg="#fbf8f1", fg=INK, bd=0,
            relief="flat", highlightthickness=1, highlightbackground=LINE,
            highlightcolor=ACCENT, insertbackground=INK, show=show,
        )
        return entry

    # ------------------------------------------------------------ actions
    def say(self, text: str, color=MUTED):
        if self.winfo_exists():
            self.status.configure(text=text, fg=color)

    def _busy(self, on: bool, text: str = ""):
        self.busy = on
        state = "disabled" if on else "normal"
        for btn in (self.btn_login, self.btn_web):
            btn.configure(state=state)
        if text:
            self.say(text)

    def _login_password(self):
        if self.busy:
            return
        user = self.var_user.get().strip()
        pwd = self.var_pwd.get()
        if not user or not pwd:
            self.say("请填写学号和密码", WARN)
            return
        self._busy(True, "正在登录…")
        threading.Thread(target=self._pw_worker, args=(user, pwd), daemon=True).start()

    def _pw_worker(self, user, pwd):
        try:
            token = auth.login_with_password(user, pwd)
            remember = bool(self.var_remember.get())
            self.app._ui_call(lambda: self._done(token, user, remember, pwd))
        except Exception as exc:
            self.app._ui_call(lambda e=exc: self._failed(str(e)))

    def _login_web(self):
        if self.busy:
            return
        self._busy(True, "正在打开登录窗口…")
        threading.Thread(target=self._web_worker, daemon=True).start()

    def _web_worker(self):
        try:
            token = auth.web_login(
                progress=lambda m: self.app._ui_call(lambda msg=m: self.say(msg, MUTED))
            )
            self.app._ui_call(lambda: self._done(token, self.var_user.get().strip()))
        except auth.AuthCancelled:
            self.app._ui_call(lambda: self._failed("已取消登录"))
        except Exception as exc:
            self.app._ui_call(lambda e=exc: self._failed(str(e)))

    def _done(self, token: str, username: str, remember: bool = False,
              password: str = ""):
        self.grab_release()
        self.destroy()
        self.app.login_dialog = None
        self.app.on_login(token, username, remember, password)

    def _failed(self, message: str):
        self._busy(False)
        self.say(message, ACCENT)

    def _cancel(self):
        self.destroy()
        self.app.root.quit()


class HomeworkDialog(tk.Toplevel):
    """作业详情：要求 / 附件 / 我的提交 / 互评，并可一键打开官方门户提交。"""

    STATUS = {0: "未提交", 1: "草稿", 2: "已提交", 3: "待批阅", 4: "已批阅", 5: "需重写"}

    def __init__(self, app, row):
        super().__init__(app.root)
        self.app = app
        self.row = row
        self.hw_id = int(row["id"])
        self.oc_id = int(row["course_id"])
        self.token = ""
        self._uid = 0
        self._detail = None
        self._peer_names = {}
        self._received = None
        self._link_tags = {}
        self._loading_names = False
        self.attachments = []
        self.title("作业 · %s" % row["title"])
        self.configure(bg=BG)
        self.minsize(680, 520)
        self._build()
        self._center(780, 660)
        self.after(60, self._load)

    def _build(self):
        pad = tk.Frame(self, bg=BG)
        pad.pack(fill="both", expand=True, padx=16, pady=14)

        tk.Label(pad, text=self.row["title"], font=FONT_T, bg=BG, fg=INK,
                 anchor="w", justify="left", wraplength=720).pack(fill="x")
        tk.Label(pad, text="%s · %s" % (self.row["course"], self.row["state"]),
                 font=FONT_S, bg=BG, fg=MUTED, anchor="w").pack(fill="x", pady=(2, 0))
        self.lbl_time = tk.Label(pad, text="", font=FONT_S, bg=BG, fg=MUTED, anchor="w")
        self.lbl_time.pack(fill="x", pady=(4, 8))
        tk.Frame(pad, bg=LINE, height=1).pack(fill="x")

        body = tk.Frame(pad, bg=BG)
        body.pack(fill="both", expand=True, pady=(8, 0))
        self.text = tk.Text(body, font=FONT, bg=PANEL, fg=INK, bd=0, relief="flat",
                            wrap="word", highlightthickness=1, highlightbackground=LINE,
                            padx=10, pady=8)
        bar = tk.Scrollbar(body, command=self.text.yview, width=12, bd=0, relief="flat")
        self.text.configure(yscrollcommand=bar.set)
        self.text.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self._set_text("正在加载…")

        tk.Label(pad, text="附件（双击打开）", font=FONT_S, bg=BG, fg=MUTED).pack(anchor="w", pady=(8, 2))
        self.files = tk.Listbox(pad, height=3, font=FONT_S, bg=PANEL, fg=INK, bd=0,
                                relief="flat", highlightthickness=1, highlightbackground=LINE,
                                activestyle="none", selectbackground="#d8cdb8",
                                selectforeground=INK, exportselection=False)
        self.files.pack(fill="x")
        self.files.bind("<Double-1>", self._open_file)

        foot = tk.Frame(pad, bg=BG)
        foot.pack(fill="x", pady=(10, 0))
        th.flat_button(foot, "关闭", self.destroy, pady=4).pack(side="right")
        self.btn_portal = th.flat_button(foot, "在门户中提交 / 互评", self._open_portal,
                                         bg="#ddd3c0", pady=4, font=FONT_B)
        self.btn_portal.pack(side="right", padx=(0, 8))
        th.flat_button(foot, "打开课程页", self._open_course, pady=4).pack(side="right", padx=(0, 8))

    def _center(self, width, height):
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry("%dx%d+%d+%d" % (width, height, (sw - width) // 2, max((sh - height) // 3, 20)))

    def _set_text(self, content: str):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", content)
        self._tag_links(content)
        # 只读但不置 disabled：disabled 状态下超链接点不动
        self.text.configure(state="normal")
        self.text.bind("<Key>", self._block_edit)

    def _block_edit(self, event):
        if event.state & 0x4:  # 只放行复制/全选，其余 Ctrl 组合（粘贴等）一律拦掉
            return None if event.keysym.lower() in ("c", "a") else "break"
        if event.keysym in ("Left", "Right", "Up", "Down", "Home", "End",
                            "Prior", "Next", "Tab", "Shift_L", "Shift_R",
                            "Control_L", "Control_R"):
            return None
        return "break"

    def _tag_links(self, content: str):
        """把正文里的 URL 变成可点击链接（作业附件 + 我的提交都能点）。"""
        self._link_tags = {}
        index = 0
        for match in re.finditer(r"https?://[^\s]+", content):
            url = match.group(0)
            tag = "link%d" % index
            index += 1
            start = "1.0 + %dc" % match.start()
            end = "1.0 + %dc" % match.end()
            self.text.tag_configure(tag, foreground="#1a5fb4", underline=True)
            self.text.tag_bind(tag, "<Button-1>", lambda _e, u=url: webbrowser.open(u))
            self.text.tag_bind(tag, "<Enter>",
                               lambda _e: self.text.configure(cursor="hand2"))
            self.text.tag_bind(tag, "<Leave>",
                               lambda _e: self.text.configure(cursor=""))
            self.text.tag_add(tag, start, end)
            self._link_tags[tag] = url

    # ------------------------------------------------------------------ 数据
    def _load(self):
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        try:
            token = self.app._token_for_open()
            if not token:
                raise api.LmsError("登录已过期，请重新登录")
            uid = self.app.ensure_user_id(token)
            data = api.fetch_homework_detail(token, uid, self.hw_id, self.oc_id)
            received = api.fetch_peer_reviews(token, self.hw_id, uid)
            self.app._ui_call(lambda: self._render(data, token, uid, received))
        except Exception as exc:
            self.app._ui_call(lambda e=exc: self._fail(str(e)))

    def _fail(self, message):
        if self.winfo_exists():
            self._set_text("加载失败：%s" % message)

    def _render(self, data, token, uid, received=None):
        if not self.winfo_exists():
            return
        self.token = token
        self._detail = data
        if received is not None:
            self._received = received
        act = data.get("activityHomework") or {}
        sub = data.get("studentHomework") or {}
        peers = data.get("peerReviewHomeworkList") or []

        submit_due = self.row.get("submit_due")
        peer_due = self.row.get("peer_due")
        parts = []
        if submit_due:
            parts.append("提交截止 " + submit_due.strftime("%Y-%m-%d %H:%M"))
        if peer_due:
            parts.append("互评截止 " + peer_due.strftime("%Y-%m-%d %H:%M"))
        left, _ = th.human_left(self.row.get("action_due"))
        if self.row.get("state_code") not in (3, 4):
            parts.append(left)
        self.lbl_time.configure(text="    ".join(parts))

        lines = []
        req = _html_text(act.get("homeworkRequest") or "") or _html_text(act.get("homeworkContent") or "")
        lines.append("【作业要求】")
        lines.append(req or "（老师没有填写文字说明）")
        lines.append("")

        lines.append("【我的提交】")
        if sub:
            status = self.STATUS.get(int(sub.get("status") or -1), "状态 %s" % sub.get("status"))
            when = _ts(sub.get("createTime"))
            lines.append("状态：%s%s" % (status, ("    提交于 " + when) if when else ""))
            mine = _parse_files(sub.get("fileUpload"))
            if mine:
                lines.append("提交的文件：")
                for name, url, size in mine:
                    lines.append("  · %s%s\n    %s" % (name, (" (%s)" % _size(size)) if size else "", url))
            text_ans = _html_text(sub.get("content") or "")
            if text_ans:
                lines.append("文字内容：" + text_ans[:500])
            if sub.get("score") is not None:
                lines.append("得分：%s" % sub.get("score"))
            if sub.get("contentComment"):
                lines.append("教师评语：" + _html_text(sub.get("contentComment"))[:300])
        else:
            lines.append("还没有提交记录。")
        lines.append("")

        lines.append("【互评】")
        # homeworkDetail.peerReviewHomeworkList = 别人评我的结果（分数是对方给我的）
        # peerReviewHomeworkDatil              = 我要去评价的作业（分数是我给对方的）
        received = peers
        given = self._received
        if received:
            lines.append("谁评了我（%d 人）：" % len(received))
            for item in received[:12]:
                lines.append("  · %s    %s" % (self._who(item), _score_text(item.get("score"))))
                comment = _html_text(item.get("comment") or "")
                if comment:
                    brief = comment.replace("\n", " ")
                    lines.append("    评语：" + (brief[:160] + "…" if len(brief) > 160 else brief))
        elif given is None:
            lines.append("谁评了我：查询中…")
        else:
            lines.append("谁评了我：暂无记录")
        lines.append("")
        if given:
            lines.append("我评的作业（%d 份）：" % len(given))
            for item in given[:12]:
                lines.append("  · %s    %s" % (self._who(item), _score_text(item.get("score"))))
        else:
            lines.append("我评的作业：无互评任务")

        self._set_text("\n".join(lines))

        self.attachments = [item[1] for item in _parse_files(act.get("fileUpload"))]
        self.files.delete(0, "end")
        for name, _url, size in _parse_files(act.get("fileUpload")):
            self.files.insert("end", "%s%s" % (name, ("  (%s)" % _size(size)) if size else ""))
        if not self.attachments:
            self.files.insert("end", "（无附件）")
        self._uid = uid
        both = list(peers) + list(self._received or [])
        missing = [p for p in both if p.get("userID") and p.get("userID") not in self._peer_names]
        if missing and not self._loading_names:
            self._loading_names = True
            threading.Thread(
                target=self._load_peer_names, args=(missing, token), daemon=True
            ).start()

    def _who(self, item) -> str:
        uid_peer = item.get("userID")
        known = self._peer_names.get(uid_peer) or {}
        raw = item.get("name")
        name = known.get("name") or (raw if raw and raw != "***" else "***")
        sid = known.get("studentid")
        return "%s（%s）" % (name, sid) if sid else name

    def _load_peer_names(self, peers, token):
        for item in peers:
            uid_peer = item.get("userID")
            try:
                user = api.fetch_peer_user(token, uid_peer, self.hw_id)
                if user:
                    self._peer_names[uid_peer] = user
            except Exception:
                pass
            time.sleep(0.08)
        self._loading_names = False
        if self._detail is not None:
            self.app._ui_call(lambda: self._render(self._detail, token, self._uid))

    # ------------------------------------------------------------------ 操作
    def _open_file(self, _event=None):
        sel = self.files.curselection()
        if not sel or not self.attachments:
            return
        idx = sel[0]
        if 0 <= idx < len(self.attachments):
            webbrowser.open(self.attachments[idx])

    def _open_portal(self):
        if not self.token:
            return
        self.btn_portal.configure(state="disabled")
        url = api.homework_portal_url(self._uid, self.hw_id, self.oc_id)
        token = self.token

        def work():
            ok = auth.open_app_window(url, token)
            if not ok:
                webbrowser.open(url)
            self.app._ui_call(lambda: self.btn_portal.configure(state="normal")
                              if self.winfo_exists() else None)

        threading.Thread(target=work, daemon=True).start()

    def _open_course(self):
        threading.Thread(target=self.app._open_worker, args=(self.oc_id,), daemon=True).start()


def _html_text(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", raw)
    text = re.sub(r"</(p|div|li|tr|h\d)>", "\n", text)
    text = re.sub(r"<li[^>]*>", "· ", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _parse_files(raw) -> list:
    if not raw:
        return []
    try:
        items = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return []
    out = []
    for item in items or []:
        if isinstance(item, dict) and item.get("filePath"):
            out.append((item.get("fileName") or "附件", item["filePath"], item.get("fileSize")))
    return out


def _score_text(value) -> str:
    return ("%s 分" % _num(value)) if value is not None else "未评"


def _num(value) -> str:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(n)) if n == int(n) else ("%.1f" % n)


def _size(value) -> str:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return ""
    if n >= 1048576:
        return "%.1f MB" % (n / 1048576)
    if n >= 1024:
        return "%.0f KB" % (n / 1024)
    return "%d B" % n


def _ts(value) -> str:
    try:
        return dt.datetime.fromtimestamp(int(value) / 1000).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""
