"""DGUT · 作业助手

东莞理工学院 LMS（优学院）课程 / 作业截止时间查看器。

  python main.py                    启动图形界面
  python main.py --cli --token XXX  命令行输出作业清单（便于自检）
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from lms import api, auth, config, theme


def asset_path(name: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", name)


def run_cli(token: str, include_ended: bool = False) -> int:
    if not api.verify_token(token):
        print("令牌无效或已过期", file=sys.stderr)
        return 2

    client = api.Client(token)
    courses = api.fetch_courses(client, include_ended=include_ended)
    print("课程 %d 门" % len(courses))
    rows = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(api.fetch_homeworks, client, int(c["id"])): c for c in courses}
        for future in as_completed(futures):
            course = futures[future]
            try:
                items = future.result()
            except Exception as exc:  # noqa: BLE001
                print("  ! %s 拉取失败：%s" % (course.get("name"), exc), file=sys.stderr)
                continue
            for hw in items:
                submit_due = theme.from_ms(hw.get("endTime")) or theme.from_ms(hw.get("startTime"))
                peer_due = theme.from_ms(hw.get("peerReviewTime"))
                state = int(hw.get("state") or 0)
                action = peer_due if (state in (1, 2) and peer_due) else submit_due
                rows.append((action, submit_due, peer_due, course.get("name", ""),
                             hw.get("homeworkTitle", ""), state))

    rows.sort(key=lambda r: (r[0] is None, r[0] or dt.datetime.max))
    print()
    print("%-17s %-17s %-12s %-30s %s" % ("提交截止", "互评截止", "剩余", "作业", "状态"))
    print("-" * 96)
    for action, submit_due, peer_due, course, title, state in rows:
        left, _ = theme.human_left(action)
        print("%-17s %-17s %-12s %-30s %s" % (
            submit_due.strftime("%Y-%m-%d %H:%M") if submit_due else "不限时",
            peer_due.strftime("%Y-%m-%d %H:%M") if peer_due else "-",
            left, title[:28], api.HW_STATE.get(state, "-"),
        ))
    print("-" * 96)
    print("共 %d 项，来自 %d 门课程，%d 次请求" % (len(rows), len(courses), client.requests))
    return 0


def run_gui() -> int:
    import tkinter as tk

    from lms.ui import App

    root = tk.Tk()
    try:
        icon = asset_path("icon.ico")
        if os.path.exists(icon):
            root.iconbitmap(default=icon)
    except Exception:
        pass
    App(root)
    root.mainloop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="DGUT 作业助手")
    parser.add_argument("--token", help="直接指定 AUTHORIZATION 令牌")
    parser.add_argument("--cli", action="store_true", help="命令行模式输出作业清单")
    parser.add_argument("--all", action="store_true", help="包含已结课课程")
    args = parser.parse_args()

    if args.cli:
        token = args.token or config.load().get("token", "")
        if not token:
            print("请用 --token 指定令牌", file=sys.stderr)
            return 2
        return run_cli(token, args.all)

    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
