"""东莞理工学院 LMS（优学院 Ulearning）接口封装。

后端地址：https://lms.dgut.edu.cn/courseapi
鉴权：请求头 Authorization: <32位token>，同时带 version: 1
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://lms.dgut.edu.cn/courseapi"
SITE = "https://lms.dgut.edu.cn"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0"
)

# 作业状态（后端 state 字段）
HW_STATE = {
    0: "未提交", 1: "待互评", 2: "互评中", 3: "待批阅", 4: "已批阅",
    5: "需重写", 6: "申诉中", 7: "申诉成功", 8: "申诉失败", 9: "逾期未交",
}
HW_TYPE = {8: "小组作业", 9: "个人作业", 3: "测验"}


class LmsError(Exception):
    pass


class TokenExpired(LmsError):
    pass


def _request(url: str, token: str | None = None, timeout: float = 15.0) -> bytes:
    headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Referer": SITE + "/",
    }
    if token:
        headers["Authorization"] = token
        headers["version"] = "1"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        return exc.read()
    except urllib.error.URLError as exc:
        raise LmsError("网络不可达：%s（校园网/VPN 是否已连接？）" % exc.reason)


class Client:
    def __init__(self, token: str, timeout: float = 15.0):
        self.token = token
        self.timeout = timeout
        self.requests = 0

    def get(self, path: str, params: dict | None = None, timeout: float | None = None):
        qs = urllib.parse.urlencode(params or {}, quote_via=urllib.parse.quote)
        url = BASE + path + (("?" + qs) if qs else "")
        self.requests += 1
        raw = _request(url, self.token, timeout or self.timeout)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise LmsError("接口返回异常：%s" % raw[:120].decode("utf-8", "replace"))
        if isinstance(data, dict):
            code = data.get("code")
            if code in (2001, 2101, 2201):
                raise TokenExpired(data.get("message") or "登录状态已失效")
            if isinstance(code, int) and code >= 1000:
                raise LmsError(data.get("message") or ("接口错误 %s" % code))
        return data


def verify_token(token: str, strict: bool = False) -> bool:
    """公开接口，校验 token 是否仍然有效。

    strict=True 时网络异常会抛出 LmsError，便于调用方区分「令牌过期」和「没网」。
    """
    if not token:
        return False
    try:
        raw = _request(f"{BASE}/users/isValidToken/{urllib.parse.quote(token)}", timeout=10)
        return raw.strip().lower() == b"true"
    except LmsError:
        if strict:
            raise
        return False


def fetch_courses(client: Client, include_ended: bool = False) -> list[dict]:
    """学生已加入的课程。publishStatus: 1=进行中, 其它=已结课归档。"""
    statuses = [1, 2, 3, 4] if include_ended else [1]
    found: dict[int, dict] = {}
    for status in statuses:
        page = 1
        while True:
            data = client.get(
                "/courses/students",
                {"keyword": "", "publishStatus": status, "type": 1, "pn": page, "ps": 100},
            )
            items = data.get("courseList") or []
            for item in items:
                found[int(item["id"])] = item
            total = int(data.get("total") or 0)
            if not items or page * 100 >= total:
                break
            page += 1
    return list(found.values())


def fetch_homeworks(client: Client, course_id: int, page_size: int = 100) -> list[dict]:
    data = client.get(
        "/homeworks/student/v2",
        {"ocId": course_id, "pn": 1, "ps": page_size},
    )
    return data.get("homeworkList") or []


def course_url(course_id: int, token: str = "") -> str:
    """课程内容页地址。

    SPA 的真实路由是 #/course/content?courseId=xx（没有 #/course/{id} 这种写法，
    那样打开只剩空壳）。带上 token 后页面的 init.js 会把它写进 AUTHORIZATION
    Cookie，浏览器没登录也能直接看。
    """
    url = f"{SITE}/courseweb/ulearning/index.html#/course/content?courseId={course_id}"
    if token:
        url += "&token=" + urllib.parse.quote(str(token), safe="")
    return url


def list_url(token: str = "") -> str:
    """课程列表页。课程详情页被学校改坏时，这里仍然可用。"""
    url = f"{SITE}/courseweb/ulearning/index.html#/index/courseList"
    if token:
        url += "?token=" + urllib.parse.quote(str(token), safe="")
    return url


# --------------------------------------------------------------------------
# 作业门户（/homework 单页应用，与 courseapi 是两套服务）
# --------------------------------------------------------------------------
HOMEWORK_BASE = "https://lms.dgut.edu.cn/homeworkapi"


def _post_json(url: str, token: str, payload: dict | None = None, timeout: float = 12.0):
    body = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={
            "Authorization": token, "version": "1", "User-Agent": UA,
            "Content-Type": "application/json", "Referer": SITE + "/",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise LmsError("网络不可达：%s" % exc.reason)
    except Exception:
        raise LmsError("接口返回异常")


def fetch_user_id(token: str) -> int:
    """作业门户用的是平台 userid（不是课程里的 classUserId）。"""
    data = _post_json(BASE + "/weLink/getUserInfo", token)
    uid = int(data.get("userid") or 0)
    if not uid:
        raise LmsError("无法获取用户信息")
    return uid


def fetch_homework_detail(token: str, user_id: int, homework_id: int, oc_id: int) -> dict:
    url = f"{HOMEWORK_BASE}/stuHomework/homeworkDetail/{homework_id}/{user_id}/{oc_id}"
    try:
        data = json.loads(_request(url, token).decode("utf-8"))
    except LmsError:
        raise
    except Exception:
        raise LmsError("作业详情返回异常")
    return data.get("result") or {}


def homework_portal_url(user_id: int, homework_id: int, oc_id: int) -> str:
    return (
        f"{SITE}/homework/#/stuDetail/{user_id}/{homework_id}"
        f"?VNK=a772bbdf&ub2=1&ocId={oc_id}"
    )


def fetch_peer_user(token: str, user_id: int, homework_id: int) -> dict:
    """互评列表里的姓名是打码的，这个接口能拿到真实姓名/学号。"""
    url = f"{HOMEWORK_BASE}/homework/historyStudentHomework/{user_id}/{user_id}/{homework_id}"
    try:
        data = json.loads(_request(url, token).decode("utf-8"))
    except Exception:
        return {}
    return ((data.get("result") or {}).get("user") or {})


def fetch_peer_reviews(token: str, homework_id: int, user_id: int) -> list:
    """我要去评价的作业列表（评价任务）：分数是我给的，附件是对方的提交。"""
    url = f"{HOMEWORK_BASE}/stuHomework/peerReviewHomeworkDatil/{homework_id}/{user_id}"
    try:
        data = json.loads(_request(url, token).decode("utf-8"))
    except Exception:
        return []
    return data.get("result") or []
