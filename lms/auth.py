"""登入方式：

1. login_with_password —— 学号 + 密码，纯 HTTP 走学校统一身份认证（金智 CAS）
2. web_login           —— 兜底：弹出 Chrome/Edge 应用窗口走 CAS，
                          登录成功后从浏览器取回 token 并立即关闭

两种方式最终都只产出一个 32 位 token，后续全部走纯 HTTP，内存占用极低。
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import re
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config
from .api import BASE, SITE, UA, LmsError, verify_token
from .aes import encrypt_password
from .ws import CDP

CREATE_NO_WINDOW = 0x08000000

CAS_BASE = "https://auth.dgut.edu.cn/authserver"
# 学校统一身份认证给平台应用签发的回调地址
CAS_SERVICE = "https://application.dgut.edu.cn/appapi/cas/fromcas"

BROWSERS = [
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
]


class AuthCancelled(Exception):
    pass


def find_browser() -> str | None:
    for path in BROWSERS:
        full = os.path.expandvars(path)
        if os.path.isfile(full):
            return full
    return None


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)), jar


def _fetch(opener, url: str, data: dict | None = None, referer: str = "",
           timeout: float = 15.0) -> tuple[int, str, str]:
    """返回 (状态码, 正文, 重定向地址)，不自动跟随跳转。"""
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/json,*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        body = urllib.parse.urlencode(data).encode("utf-8")
    else:
        body = None
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, raw.decode("utf-8", "replace"), resp.headers.get("Location", "")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, raw.decode("utf-8", "replace"), exc.headers.get("Location", "")
    except urllib.error.URLError as exc:
        raise LmsError("网络不可达：%s（校园网/VPN 是否已连接？）" % exc.reason)


def _cookie_token(jar) -> str | None:
    for cookie in jar:
        if cookie.name.upper() == "AUTHORIZATION" and cookie.value:
            return cookie.value
    return None


def _token_in_url(url: str) -> str | None:
    if not url:
        return None
    query = urllib.parse.urlparse(url).query
    for key, value in urllib.parse.parse_qsl(query):
        if key.upper() in ("AUTHORIZATION", "TOKEN") and len(value) >= 16:
            return value
    return None


def _token_in_text(text: str) -> str | None:
    m = re.search(r"AUTHORIZATION=([0-9A-Za-z]{16,64})", text or "")
    return m.group(1) if m else None


def _field(html: str, name: str) -> str:
    m = re.search(r'id="%s"[^>]*value="([^"]*)"' % name, html)
    if m:
        return m.group(1)
    m = re.search(r'name="%s"[^>]*value="([^"]*)"' % name, html)
    return m.group(1) if m else ""


def _error_text(html: str) -> str:
    """从 CAS 返回页里提取错误提示（提示被包在嵌套 span 里）。"""
    for anchor in ('id="showErrorTip"', 'id="msg"', 'class="form-error"'):
        pos = html.find(anchor)
        if pos < 0:
            continue
        end = html.find("</span>", pos)
        chunk = html[pos:end] if end > pos else html[pos:pos + 200]
        chunk = chunk[chunk.find(">") + 1:] if ">" in chunk else chunk
        text = re.sub(r"<[^>]+>", " ", chunk)
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            return text[:80]
    return ""


# --------------------------------------------------------------------------
# 方式一：CAS 账号密码（纯 HTTP）
# --------------------------------------------------------------------------
def cas_login(username: str, password: str, timeout: float = 25.0) -> str:
    opener, jar = _opener()
    login_url = "%s/login?service=%s" % (CAS_BASE, urllib.parse.quote(CAS_SERVICE, safe=""))

    status, html, _ = _fetch(opener, login_url, timeout=timeout)
    if status != 200:
        raise LmsError("统一身份认证页面打不开（HTTP %s）" % status)

    salt = _field(html, "pwdEncryptSalt")
    execution = _field(html, "execution")
    lt = _field(html, "lt")
    if not execution:
        raise LmsError("未解析到登录表单参数，认证页面可能已改版")

    form = {
        "username": username,
        "password": encrypt_password(password, salt),
        "captcha": "",
        "rememberMe": "true",
        "_eventId": "submit",
        "cllt": "userNameLogin",
        "dllt": "generalLogin",
        "lt": lt,
        "execution": execution,
    }

    # 浏览器提交时表单 action 会被追加 ?service=，缺了它 CAS 不知道回跳地址
    status, body, location = _fetch(
        opener, login_url, data=form, referer=login_url, timeout=timeout
    )
    if status >= 500:  # 偶发 5xx，重试一次
        time.sleep(0.6)
        status, body, location = _fetch(
            opener, login_url, data=form, referer=login_url, timeout=timeout
        )

    tip = _error_text(body)
    if tip and not location:
        if "验证码" in tip:
            raise LmsError(
                "本次登录需要输入验证码。\n请改用「打开认证页登录」，在弹出窗口里完成一次登录。"
            )
        raise LmsError(tip)

    token = _cookie_token(jar) or _token_in_url(location) or _token_in_text(body)
    if token and verify_token(token):
        return token

    # 跟随 CAS → 应用 → 平台 的跳转链，沿途收集令牌
    hops = 0
    url = location
    while url and hops < 8:
        hops += 1
        url = urllib.parse.urljoin(login_url, url)
        token = _token_in_url(url)
        if token and verify_token(token):
            return token
        status, body, location = _fetch(opener, url, referer=CAS_BASE + "/login", timeout=timeout)
        token = (_cookie_token(jar) or _token_in_url(url)
                 or _token_in_url(location) or _token_in_text(body))
        if token and verify_token(token):
            return token
        if status >= 400:
            break
        url = location

    raise LmsError(
        "统一身份认证未返回登录令牌。\n"
        "若账号密码无误，可能是账号被要求验证码，请改用「统一身份认证登录」窗口。"
    )


def login_with_password(username: str, password: str, timeout: float = 25.0) -> str:
    if not username or not password:
        raise LmsError("请填写学号和密码")
    return cas_login(username.strip(), password, timeout=timeout)


# --------------------------------------------------------------------------
# 方式二：内嵌浏览器走 CAS（验证码 / 认证页改版时的兜底）
# --------------------------------------------------------------------------
def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _json_get(url: str, timeout: float = 2.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _kill_tree(pid: int):
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
            timeout=10,
        )
    except Exception:
        pass


def _browser_args(profile: str, url: str, port: int) -> list[str]:
    return [
        "--app=" + url,
        "--remote-debugging-port=%d" % port,
        "--remote-allow-origins=*",
        "--user-data-dir=" + profile,
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--no-service-autorun",
        "--suppress-message-center-popups",
        "--disable-features=msEdgeSyncPromo,msEdgeIdentityFeature,msImplicitSignin,"
        "SigninInterception,msEdgeSidebarV2,msEdgeVisualRejuv",
        "--window-size=1020,760",
    ]


def web_login(progress=None, timeout: float = 300.0, stop_flag=None) -> str:
    """打开 CAS 登录页，登录成功后自动取回令牌并关闭浏览器。"""
    browser = find_browser()
    if not browser:
        raise LmsError("未找到 Chrome 或 Edge，请安装后再试")

    port = _free_port()
    profile = os.path.join(config.data_dir(), "browser-profile")
    os.makedirs(profile, exist_ok=True)
    login_url = "%s/login?service=%s" % (CAS_BASE, urllib.parse.quote(CAS_SERVICE, safe=""))

    proc = subprocess.Popen(
        [browser] + _browser_args(profile, login_url, port),
        creationflags=CREATE_NO_WINDOW,
    )
    if progress:
        progress("在弹出的窗口中完成统一身份认证，成功后自动关闭…")

    cdp = None
    cdp_url = ""
    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            if stop_flag and stop_flag():
                raise AuthCancelled()
            if proc.poll() is not None:
                raise AuthCancelled()
            try:
                targets = _json_get("http://127.0.0.1:%d/json/list" % port)
            except Exception:
                time.sleep(0.3)
                continue

            for target in targets:
                if target.get("type") != "page":
                    continue
                token = _token_in_url(target.get("url", ""))
                if token and verify_token(token):
                    return token

                ws_url = target.get("webSocketDebuggerUrl")
                if not ws_url:
                    continue
                try:
                    if cdp is None or cdp_url != ws_url:
                        if cdp:
                            cdp.close()
                        cdp = CDP(ws_url, timeout=3)
                        cdp_url = ws_url
                    for cookie in cdp.cookies():
                        if cookie.get("name", "").upper() == "AUTHORIZATION":
                            value = cookie.get("value", "")
                            if value and verify_token(value):
                                return value
                except Exception:
                    cdp = None
            time.sleep(0.4)
        raise LmsError("等待登录超时，请重试")
    finally:
        if cdp:
            cdp.close()
        _kill_tree(proc.pid)


def open_app_window(url: str, token: str = "", timeout: float = 12.0) -> bool:
    """用 Chrome/Edge 的应用窗口（无地址栏）打开一个页面，并注入登录令牌。

    独立临时 profile，不会和用户日常浏览器互相干扰；窗口留给用户自己关。
    """
    browser = find_browser()
    if not browser:
        return False
    port = _free_port()
    base = os.path.join(tempfile.gettempdir(), "DGUT-LMS")
    try:
        os.makedirs(base, exist_ok=True)
        profile = tempfile.mkdtemp(prefix="portal-", dir=base)
    except OSError:
        profile = tempfile.mkdtemp(prefix="dgut-portal-")

    proc = subprocess.Popen(
        [browser] + _browser_args(profile, url, port),
        creationflags=CREATE_NO_WINDOW,
    )
    target = None
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            for item in _json_get("http://127.0.0.1:%d/json/list" % port):
                if item.get("type") == "page" and item.get("webSocketDebuggerUrl"):
                    target = item
                    break
        except Exception:
            pass
        if target:
            break
        if proc.poll() is not None:
            return False
        time.sleep(0.25)

    if not target:
        _kill_tree(proc.pid)
        return False

    cdp = None
    try:
        cdp = CDP(target["webSocketDebuggerUrl"], timeout=8)
        cdp.call("Network.enable")
        if token:
            cdp.call("Network.setCookie", {
                "name": "AUTHORIZATION", "value": token,
                "domain": ".dgut.edu.cn", "path": "/",
            })
        cdp.call("Page.reload", {"ignoreCache": True})
        return True
    except Exception:
        _kill_tree(proc.pid)
        return False
    finally:
        if cdp:
            cdp.close()
