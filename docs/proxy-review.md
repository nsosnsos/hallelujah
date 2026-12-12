# proxy 分支：浏览器代理实现评审

> 本文记录重构前的评审结果。后续已采用独立站点、独立进程的只读方案，当前安装步骤与运行限制见 [代理服务说明](../proxy_service/README.md)。

范围：`11e1288..62af0f3`，2026-11-16 的 7 次提交，6 个文件，新增 227 行、删除 96 行。行号以 `62af0f3` 为准。

**结论：建议暂缓合并。** 用 pywb 接手网页重写有价值，但现有依赖无法一起安装；即使临时拼好环境，中文路径、编码保真、路径前缀、错误反馈也存在可复现的问题。建议保留 Flask 的页面与登录入口，把 pywb 移到独立运行环境和独立站点，先交付只读浏览。

## 1. 七次提交如何组成一个功能

| 提交 | 变更 | 评审要点 |
|---|---|---|
| `ba07d00` | `requirements.txt:2` 增加 `pywb>=2.7.0,<3.0` | 与第 19 行 redis 客户端版本冲突 |
| `24b0436` | `hallelujah/__init__.py:13–15,71` 导入时执行 `monkey.patch_all()`，工厂创建 pywb | 影响所有导入应用的进程；从本提交起引用尚未提交的模块 |
| `37a862c` | `hallelujah/main/views.py:401–427` 拆成入口与 WSGI 转接路由 | 登录检查覆盖两个路由；移除旧 GET/POST 抓取和 HTML 改写 |
| `7d6c1fe` | `hallelujah/templates/main/proxy.html:6–53` GET 表单、iframe 导航、简化尺寸计算 | 删除不可靠的 iframe 内部事件拦截；表单能力没有被完整接替 |
| `2765293` | `hallelujah/pywb_proxy.py:1–111` 增加 URL 校验、中间件、`$live` 集合 | 至此模块引用才齐全；URL 处理分散在多个层次 |
| `d1552ca` | `test/test_pywb_proxy.py` 增加 7 个单元测试 | 只测校验、路径提取及一次中间件拒绝，未经过 Flask 和真实 pywb 路由 |
| `62af0f3` | `hallelujah/main/views.py:6` 显式导入 `urllib.parse` | 消除对间接导入的依赖，未改变编码策略 |

如果要求每个提交可独立构建，应把模块引入提前或合并中间提交，并先解决依赖问题。

## 2. 实际方案与数据流

这是应用内的网页重写代理。浏览器访问应用生成的 URL，服务端获取目标页面并重写资源引用；它不会接管浏览器的全部网络流量。`$live` 表示实时取回，代码没有配置录制归档。

旧版由 `requests` 下载内容，BeautifulSoup 只处理少数标签属性，甚至把部分 JavaScript 当 HTML 解析。前端尝试在 iframe 初始文档上监听点击和提交，导航后文档会更换。新版把内容重写和浏览器运行时适配交给 pywb，减少了自维护的 HTML 规则。但能打开外框、能显示正文、能完成站点交互是三个不同的验收标准。

```text
浏览器 /proxy（登录）
  → 输入框回车，补 https://，encodeURIComponent，设置 iframe.src
  → GET /proxy?url=...（登录）
  → validate_target_url → 去掉 fragment → quote → 302
  → GET /pywb/live/https://example.com/...（登录）
  → 复制 environ，设置 SCRIPT_NAME、PATH_INFO
  → Response.from_app → PywbURLGuard → FrontEndApp
  → 回放外框、运行时脚本、正文与子资源请求
  → pywb 内部 WarcServer → $live 实时取回 → 重写响应
```

- **入口校验**（`pywb_proxy.py:16–61`）：长度上限 8192，仅接受 HTTP(S) 及对应标准端口，拒绝用户信息、本地主机名及非公网 IP；域名用 `getaddrinfo` 解析，逐一检查返回地址。DNS 失败也被归为 `ValueError`。
- **转接**（`main/views.py:417–427`）：保留请求环境及查询串，将 `/pywb` 加入 `SCRIPT_NAME`，把剩余路由参数写回 `PATH_INFO`。`Response.from_app` 把 WSGI 状态、响应头和响应体转回 Flask。
- **二次校验**（`pywb_proxy.py:64–104`）：从 `/live/` 路径提取目标，识别 `mp_`、`im_` 等修饰符。目标缺失时返回 400，校验失败返回 403；集合首页和静态资源交给 pywb。它检查的是传入路径，不能据此证明实际出站连接符合策略。
- **真实运行成本**：本次检查的 pywb 2.11.1 在 `apps/frontendapp.py:85,104` 创建本地临时端口的 GeventServer，默认启用 `framed_replay`；`apps/rewriterapp.py:51–55` 使用 `mp_` 加载回放正文。应用自身又套了一层 iframe，首屏涉及多次请求，单测外框不代表正文已取回。

## 3. 按优先级处理

### P0：依赖无法解析，功能影响整个应用启动

执行 `python -m pip install --dry-run -r requirements.txt` 返回 `ResolutionImpossible`。本次解析到的 pywb 2.7.x 要求 `redis<3.0`，2.9.1、2.10.x、2.11.x 要求 `redis==2.10.6`，均与 `redis>=4.5.4` 无交集。冲突发生在 Python 客户端，升级 Redis 服务端无效。生产配置 `hallelujah/config.py:128–132` 用该客户端保存 Flask 会话；测试配置用 CacheLib，无法验证生产会话兼容性。

**建议**：将 Flask 和 pywb 的依赖分别锁定，在不同虚拟环境或容器启动。主应用移除对 gevent、pywb 的强制导入；浏览器代理未启用或服务不可用时，仅代理页面返回明确的不可用提示。CI 分别执行干净安装、`pip check` 和启动检查，再运行两者的集成测试。不要依靠跳过依赖检查或直接降级主应用 redis 来发布。

### P0：第三方页面与主站缺少明确隔离

`proxy.html:13` 使用 `sandbox="allow-scripts allow-same-origin"`，回放页面又挂在主站 `/pywb/`。路径不同并不产生不同的浏览器源。`login_required` 控制访问者，`no-referrer` 控制来源信息，两者均不能替代页面隔离。`main/views.py:422–427` 还复制了整个请求环境；哪些字段会到达上游取决于 pywb 的处理，不能只凭这一行判定实际转发结果。

**建议**：把回放内容放到独立站点，主站会话限定在主站；代理入口单独鉴权，只向代理传递必要的授权结果。明确请求头、响应头、Cookie、浏览器存储与出站访问策略，在实际联网层统一落实目标限制。独立部署后应验证目标浏览器的第三方 Cookie 策略；若嵌入模式不能稳定保持代理会话，优先使用独立顶层页面。不要用扩大主站 Cookie 作用域的方式解决。以上是架构要求，未对目标站点进行安全测试。

### P1：URL 多次转换，导致中文异常和资源定位错误

| 输入或环境 | 实测或代码行为 | 修复方向 |
|---|---|---|
| `https://example.com/中文` | Flask 路由参数是 Unicode；写回 `PATH_INFO` 后，真实 pywb 路由触发 `UnicodeEncodeError: latin-1` | 从原始 WSGI `PATH_INFO` 移除挂载前缀，保留 WSGI 字符串约定，不用已解码的 Flask 参数重建 |
| `/a%2Fb` | 模拟 Gunicorn 仅提供 `RAW_URI` 时，pywb 重写入口收到 `/a/b`；提供完整 `REQUEST_URI` 时保留 `/a%2Fb` | 在网关保留原始请求目标，统一原始 URI、挂载前缀和查询串；验证真实 Gunicorn 链路 |
| `?x=a+b&y=1` | 302 的查询串变成 `?x=a%2Bb&y=1`，按表单规则解析时空格变为字面加号 | 区分外层 `url` 参数编码与目标 URL 内层编码，避免整串再次引用 |
| `#news` 或 `#/route` | `views.py:413` 显式清空片段，锚点与哈希路由信息丢失 | 在浏览器侧保留片段，并验证 pywb 外框到正文的同步 |
| `X-Forwarded-Prefix: /app` | 302 仍为 `/pywb/...`，前端第 25 行也写死 `/proxy` | 前端读取 `form.action`，后端用配置的代理基址或由 Flask 生成挂载前缀 |

根因是浏览器、Flask、WSGI 和 pywb 使用了不同的 URL 表示。`pywb_proxy.py:66` 还对路径执行 `unquote`；pywb 2.11.1 的 `apps/frontendapp.py:489–498` 优先使用匹配前缀的 `REQUEST_URI`，否则用路由值拼接 `QUERY_STRING`。应定义一个 URL 转换边界，保留原始编码，并断言**重写入口收到的目标**。仅检查 302 的字符串不够。

### P1：错误码被全局处理器改写，用户看到首页

`views.py:410–412` 对无效 URL 调用 `abort(400)`；`hallelujah/__init__.py:108–124` 对非 API 错误调用 `redirect_back("main.index")`，而 `utility.py:69–73` 在给定 endpoint 时直接重定向。实测无效协议返回 `302 → /`。中间件直接返回的 WSGI 400/403 则不会走这套异常处理，导致同一页面的错误表现不同。

**建议**：代理入口直接返回带状态码的错误模板，或在全局处理器中为代理端点保留状态；区分格式错误 400、策略拒绝 403、上游失败 502、超时 504。给 iframe 提供可理解的错误说明和重试入口。DNS 解析失败不应全部提示为 URL 不允许。

### P1：明确只读范围，交互站点目前无法完整工作

`/proxy` 显式只开放 GET，`/pywb/` 使用 Flask 默认方法，实测 POST 返回 405。iframe 也没有 `allow-forms`，原生表单提交受限，包括 GET 表单。旧版虽有 POST 分支，但只转发了 `request.form`，不能视为完整的交互代理。

**建议**：第一版明确“只读浏览”，在页面提示限制。若产品要求交互，先完成站点隔离，再一起设计表单权限、方法、请求体、重定向和会话语义；用受控页面分别验证原生表单、XHR/fetch、上传与导航。仅增加 `methods=["POST"]` 不能解决整条链路。

### P1：运行模型与资源预算没有同步调整

- `monkey.patch_all()` 在包导入时执行，影响主站、CLI 和测试。每次 `create_app()` 都初始化带内部服务器的 pywb；`test/test_base.py:12–22` 每个测试建应用，清理仅涉及数据库和上下文。应由独立服务管理服务器启停；过渡期使用延迟初始化和显式测试清理。
- `service.conf:10` 使用 Gunicorn 默认同步 worker，`flasky.sh:183` 只启动一个 worker。打补丁不等于切换 Gunicorn worker 类型。页面及大量资源会占用主站请求处理能力。应隔离进程池，分别测主站延迟与代理吞吐。
- 旧版显式传 `SYS_REQ_TIMEOUT=10`，新版没有将它接入 pywb。pywb 有自己的超时参数，不能据此断言完全无超时。应明确连接、读取、整体时限、最大响应量和并发预算，并验证慢响应与客户端取消时能释放资源。
- 域名首跳在入口和中间件均解析，后续资源也重复校验。先按页面测 DNS 次数、耗时与首屏延迟，再决定是否在统一出站层复用解析结果；避免用长期缓存替代实际连接策略。

### P2：日志、前端和持续集成

- `hallelujah/__init__.py:130–134` 记录完整 `request.url`，目标地址及查询参数可能同时进入入口和资源日志。代理路由改记请求 ID、阶段、状态、耗时、响应量；网关日志同步处理路径和查询串。
- `proxy.html:20–33` 只监听键盘回车，直接阻止默认提交，空值和非键盘提交的行为不同。改为统一处理 `submit`，先 `trim` 和补协议，再校验；保留无 JS 场景的表单 `target`。使用 CSS 弹性布局替代手工计算 iframe 高度。
- 对 4 个变更 Python 文件执行仓库 Flake8，得到 19 项：14 个 E402、2 个 F401、C901、E306、E501 各 1 个。移出全局补丁、清理 `requests`/`BeautifulSoup` 导入、拆分校验函数、修正测试格式。`.github/workflows/python-app.yml:6–10` 仅覆盖 `master`、`dev` 的推送及目标分支 PR，直接推送 `proxy` 不触发该工作流。
- `README.md:29` 仍是旧版描述，应更新用途、只读范围、部署依赖及已验证的浏览器能力。

## 4. 验证证据与合并门槛

本次使用 Python 3.12。原环境缺少 gevent；标准依赖安装预检失败。将 pywb 2.11.1 及其依赖安装到临时目录，优先加载该目录并启用其 site 配置，在 Flask testing 配置下验证。此环境不满足仓库的 redis 版本约束，不能作为生产安装通过的证据。

| 验证 | 结果 |
|---|---|
| `git diff --check proxy~7 proxy` | 通过 |
| `python -m unittest test.test_pywb_proxy`（临时依赖环境） | 7/7 通过 |
| Flask 测试客户端，关闭登录检查，仅测路由 | `/pywb/live/` 和 `/pywb/static/wombat.js` 均 200；无效协议 302 到首页；POST 405；部署前缀丢失 |
| 模拟 DNS，使用真实 pywb 路由，在 `render_content` 处截取目标 | 复现中文编码异常、编码斜杠差异、查询串变化；未向真实目标站发请求 |
| 真实浏览器、生产 Redis 会话、实际 Gunicorn 部署、完整测试套件 | 未验证 |

**建议按以下顺序验收：**

1. 两套环境均可从空环境安装并启动；代理服务停止时，主站登录、文章、媒体和 CLI 正常。
2. 用本地受控的上游替身验证主文档、CSS、图片、脚本、重定向和错误状态；比对上游最终收到的路径和查询串。覆盖中文、`%2F`、`+`、`%2B`、重复参数、哈希路由、根路径与子路径部署。
3. 浏览器端验证登录与退出、站点隔离、外框和正文加载、链接导航、只读提示；断言正文内容和资源实际显示，不以外框 200 作为成功条件。
4. 在部署同款网关和 worker 配置下测试慢响应、大文件、并发资源及取消请求；记录主站 P95 延迟、代理首屏时间、错误率和资源回收情况。完成 Flake8 与全量回归后再合并。
