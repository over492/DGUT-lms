# DGUT-LMS · 作业助手

东莞理工学院 LMS（优学院 Ulearning）的 Windows 桌面客户端。登录后列出自己所有课程的作业，把**提交截止**与**互评截止**分列显示，支持查看作业详情、打开官方提交/互评页面、导出 CSV。

- 运行时零第三方依赖：Python 标准库 + Tkinter，常驻内存约 25–40 MB
- 账号密码只存本机（Windows DPAPI 加密），程序不向任何第三方上传数据
- 只读为主：不替你交作业、不刷分、不改动服务端数据

> 本项目仅用于个人查看自己的课程与作业信息。使用前请确认你所在学校对信息系统访问的相关规定；因使用本项目产生的后果由使用者自行承担。

---

## 功能

- 汇总全部进行中课程（可选包含已结课）的作业，按剩余时间排序，逾期 / 今日 / 三天内分色标记
- 提交截止、互评截止、剩余时间、得分分列显示；统计栏给出待办、逾期、已出分、含互评数量
- 双登录方式：学号密码直连统一身份认证；需要验证码时可用浏览器窗口兜底
- 「记住账号密码」：密码经 Windows DPAPI 加密，仅本机本用户可解；令牌过期自动续期
- 双击作业 → 软件内详情窗：作业要求、附件、我的提交、双向互评明细（姓名 / 学号 / 分数 / 评语）
- 一键打开官方作业门户的无地址栏窗口完成提交与互评；正文中的文件链接可直接点击打开
- 导出 CSV（UTF-8 BOM，Excel 直接打开）

---

## 快速开始

### 直接使用（无需 Python）

从 GitHub Releases 下载 `DGUT-LMS.exe`，双击运行，需连接校园网或学校 VPN。

### 从源码运行

```bat
python main.py
```

要求 Windows + Python 3.10 以上（官方安装包自带 tkinter）。

命令行自检（不弹窗，直接打印作业清单）：

```bat
python main.py --cli --token <你的32位令牌>
```

### 打包成单文件 exe

```bat
pip install -r requirements.txt
build.bat
```

产物为 `dist\DGUT-LMS.exe`，约 13 MB。若目标机器限制了 TEMP 目录，可改用目录模式：

```bat
pyinstaller --noconfirm --windowed --name DGUT-LMS main.py
```

---

## 隐私与安全

- 令牌与「记住账号密码」产生的密文保存在 `%APPDATA%\DGUT-LMS\config.json`，**该文件不纳入版本控制**
- 密码使用 Windows `CryptProtectData` 加密，只有同一台机器、同一个 Windows 账户能解开；复制到别的电脑也解不开
- 程序只在本地读取课程信息，不上传任何数据；「注销」只清令牌，取消勾选后再次登录会删除已保存的密码
- 网页登录只在必要时短暂拉起 Chrome/Edge，取回令牌后立即关闭；不会常驻浏览器进程

---

## 实现说明

### 站点与接口

LMS 前端是 RequireJS 单页应用，后端是 Spring Boot。Cookie `urlStyle=2` 时所有接口走同域 `/courseapi`，鉴权要求请求头：

```
Authorization: <32位令牌>
version: 1
```

主要接口：

| 用途 | 方法 | 路径 |
| --- | --- | --- |
| 令牌校验 | GET | `/courseapi/users/isValidToken/{token}` |
| 学生课程列表 | GET | `/courseapi/courses/students?keyword=&publishStatus=1&type=1&pn=1&ps=100` |
| 课程作业列表 | GET | `/courseapi/homeworks/student/v2?ocId={courseId}&pn=1&ps=100` |
| 统一身份认证 | GET/POST | `/authserver/login?service=<应用回调地址>` |
| 平台用户信息 | POST | `/courseapi/weLink/getUserInfo` |
| 作业详情 | GET | `/homeworkapi/stuHomework/homeworkDetail/{homeworkId}/{userId}/{courseId}` |
| 我评价的作业 | GET | `/homeworkapi/stuHomework/peerReviewHomeworkDatil/{homeworkId}/{userId}` |

时间戳均为**毫秒**。`state`：0 未提交、1 待互评、2 互评中、3 待批阅、4 已批阅、5 需重写、6 申诉中、7 申诉成功、8 申诉失败、9 逾期未交。

`endTime` 是提交截止，`peerReviewTime` 是互评截止；开了互评的作业有两个截止时间，倒计时按当前阶段选其中一个。

### 登录流程

学号密码登录与页面 `login.js` 一致：

1. `GET /authserver/login?service=<回调地址>`，取 `pwdEncryptSalt`、`execution`、`lt`
2. 密码加密：`AES-128-CBC + PKCS7`，key 为 `pwdEncryptSalt`，iv 为 16 位随机串，明文为「64 位随机串 + 密码」，结果 Base64
3. `POST` 回同一 URL（**必须带 service**），字段：`username`、`password`、`captcha`、`rememberMe`、`_eventId=submit`、`cllt=userNameLogin`、`dllt=generalLogin`、`lt`、`execution`
4. 沿 CAS → 应用回调 → 平台的跳转链，从 Set-Cookie / URL 中取 `AUTHORIZATION`

AES 与 DPAPI 均为纯标准库实现，见 `lms/aes.py`、`lms/secret.py`。

### 互评的两个方向

| 数据源 | 含义 | 分数归属 |
| --- | --- | --- |
| `homeworkDetail.peerReviewHomeworkList` | 别人评了我的作业 | 对方给我分 |
| `peerReviewHomeworkDatil` | 我要去评价的作业 | 我给对方分 |

列表中的姓名是打码的，用 `GET /homeworkapi/homework/historyStudentHomework/{peerUserId}/{peerUserId}/{homeworkId}` 可取得真实姓名与学号。提交与评分这类写操作仍留在官方门户完成。

---

## 目录结构

```
main.py          入口（GUI / CLI）
lms/api.py       接口封装、字段与状态映射
lms/auth.py      CAS 账号密码登录 + 浏览器 CDP 兜底
lms/aes.py       纯 Python AES-128-CBC（按 CAS 页面规则加密密码）
lms/ws.py        极简 WebSocket 客户端（CDP 通信，无第三方库）
lms/ui.py        Tkinter 界面
lms/theme.py     配色、字体、内存读取
lms/secret.py    Windows DPAPI 加解密（保存密码用）
lms/config.py    配置读写
assets/          窗口与 exe 图标
build.bat        PyInstaller 打包脚本
requirements.txt 打包依赖（运行时不需要）
```

---

## 已知限制

- 仅支持 Windows；需要校园网或学校 VPN
- 课程详情页由平台前端提供，若学校发版出错，软件里「打开课程页」同样会受影响；作业相关功能走独立服务，不受影响
- 课程总评成绩依赖平台是否配置考核方案；未配置时只能显示每份作业的批阅得分
- 平台接口或 CAS 页面改版后，需要同步调整 `lms/api.py` / `lms/auth.py`

---

## License

[MIT](LICENSE)
