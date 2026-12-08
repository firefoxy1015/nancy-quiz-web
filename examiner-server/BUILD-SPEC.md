# AI Examiner（考官机器人）— 完整设计与制作方案 v1.0

> 2026-10-11。写给接手的下一位工程师/模型（计划用 Claude Opus 5.5）。本文假设你没读过本仓库任何对话记录。
> 读完本文 + 本目录下的代码，你应该能独立把剩余工作做完。所有决策理由都写在这里，不要重新发明。

---

## 0. 一句话

在 `firefoxy1015.github.io/nancy-quiz-web`（BC 省 EMR/PCP 急救员考证备考站，纯静态 GitHub Pages）上，加一个"和模拟考官对话做 EMALB 实操模考"的功能：考官按官方评分手册给信息、计时、扣分、出成绩单；**大模型只负责听懂考生说了什么并用剧本回话，打分由确定性引擎完成**。

当前状态：**P1 完成并本地验证通过，未部署、未推送。** 3 个考站剧本就绪，引擎 12 项金标准测试全过，端到端（真实模型）跑通，前端含语音。

---

## 1. 不可违反的项目规则（用户立的，踩了会返工）

1. **只在用户说「推」/「推送」时才 `git push`。** 本地 commit 随时可以。线上有考生在用，半成品绝不上线。
2. **改了 css/js 必须升版本串**：`index.html` 里的 `?v=N`（css + app.js）和 `src/*.js` 里所有 `?v=N` import 必须同号。目前 **v20**。只改 `data/` 时升 `src/app.js` 里的 `DATA_V`。同名模块 URL 会被缓存，不升号=用户看不到改动。
3. **PowerShell 的 `Set-Content -Encoding utf8` 会加 BOM**，git diff 会脏。写文件用 Python（`io.open(..., newline='')`）或 Write 工具。改完查 `head -c3`。
4. **bash heredoc 在这个环境里不可靠**（多段 heredoc 常报 "unexpected EOF while looking for matching"）。补丁脚本先用 Write 写到 scratchpad 再 `python` 执行。
5. **任何模型/代理的产出都必须独立复核**（用户原话"SONNET比较笨，必须检查它的工作"）：跑闸门脚本、抽查数字回源、读中文通顺度。
6. **省 token**：代理一次写 2-3 份内容、共用公共材料；代理被限额杀掉后用 SendMessage 原地唤醒（上下文还在），不要重开。
7. **浏览器里的 `confirm()` / `alert()` 不可用**（内嵌浏览器和部分手机拦截）。已改成"两步点击确认"（`armed()`），新按钮沿用。
8. 网站默认**纯英文**，中文/双语要用户点右上角按钮；考试内容本身全英文（真实考试如此），界面 chrome 双语用 `t(en, zh)` / `bi(en, zh)`。
9. EMR 赛道全站蓝色、PCP 青色（`html[data-track]` 驱动 `--accent`），新 UI 一律用 CSS 变量，不写死颜色。
10. 不做付费墙。用量保护只用"每设备每日 4 场"。

---

## 2. 官方依据（全部已数字化，别去重新解读 PDF）

| 文件 | 在哪 | 用途 |
|---|---|---|
| EMALB《Practical Examination Grading Criteria》2025-03 | `data/practical/rubric.json`（58 个评分项、三档权重、官方错误原句 EN/ZH、autoFails、附录 A 止痛规则、计时规则） | **引擎扣分的唯一依据**；所有 `errorEn` 必须是这里的原句 |
| 原文 txt | `D:\Claude\bcexam-sources\grading-criteria.txt`（39 页） | 查考官行为规范原文 |
| BC《Provincial Examination Guidelines》2026-06-15 | `D:\Claude\bcexam-sources\bc-exam-guidelines.txt`（94 页） | 协议/药物/技能标准；剧本数字回溯的语料 |
| 场景库 | `data/practical/scenarios.json`（16 通用）+ `emr-*.json`（20 EMR 专属）+ `scenarios-2.json`（10 通用，2026-10-27）= 46 场 | 剧本的源材料（派遣、11 幕考官脚本、期望动作+权重、两套体征、交接范本、PCR 要点） |
| 产品计划书 | `EXAMINER-BOT-PLAN.md` | 背景、考试流程、通道实测 |

考试流程要点：1 内科 + 1 创伤，各 40 分钟硬停；RTC 15 分钟内打包（"on the cot with straps secured"）、非 RTC 30 分钟；场后 5 分钟 PCR；100% 起扣、70% 及格；考官只评不教。

---

## 3. 架构

```
浏览器（静态站，GitHub Pages）                        服务端（FastAPI，Render，无状态）
┌──────────────────────────────┐   HTTPS/JSON    ┌───────────────────────────────┐
│ src/examiner.js              │ ──────────────▶ │ main.py   路由/CORS/日限额      │
│  hub → brief → live → pcr    │                 │ engine.py 事件合并+计时+扣分    │
│  → result                    │ ◀────────────── │ prompts.py 系统提示+tool schema │
│ 整场 run 存 localStorage     │                 │ llm.py    通道（cc-vibe→官方）  │
│ 语音：SpeechRecognition/TTS  │                 │ sheets/*.json 剧本（考生看不到）│
└──────────────────────────────┘                 └───────────────────────────────┘
```

**无状态**：浏览器每次调用都带上整场 `log`（对话）和 `events`（已记录事件），服务端重建上下文。刷新/断网不丢；服务端不存任何会话。

### 3.1 文件地图（`examiner-server/`）

| 文件 | 职责 | 行数级别 |
|---|---|---|
| `main.py` | `/health`、`GET /api/examiner/scenarios`、`POST /api/examiner/start|turn|finish`；CORS 白名单；每设备日限额（内存，按日期清零）；事件归一化；体征由引擎拼句 | ~230 |
| `engine.py` | 剧本加载；体征组推导；解锁条件；状态变化；`merge_events`；`format_vital`；`score()` 评分表 | ~330 |
| `prompts.py` | 考官规范（系统提示）；`examiner_turn` / `closing_review` / `write_feedback` 三个 tool schema；收尾评审提示 | ~190 |
| `llm.py` | Anthropic SDK 客户端，`base_url` 指向 cc-vibe；官方 API 备用；通道熔断；`tool_call()` 带一次"必须调工具"重试 | ~60 |
| `sheets/<id>.json` | 剧本（见 §5）；`*.skeleton.json` 是生成器产物，可删 | 40-45 KB/份 |
| `tools/build_skeleton.py` | 从场景 JSON 生成剧本骨架 | |
| `tools/verify_sheet.py` | 剧本五道闸门（schema/触发线索/官方原句/数字回溯/一致性） | |
| `tools/e2e_candidate.py` | 脚本化考生走完整场，打印对话、事件、成绩表（花真实模型调用） | |
| `tests/test_engine.py` | 引擎金标准测试（不碰模型、不碰磁盘剧本） | 12 个 |
| `SHEET-SCHEMA.md` | 剧本字段定义 + 作者规则 | |
| `render.yaml` / `requirements.txt` / `README.md` | 部署 | |

前端：`src/examiner.js`（~330 行）；路由在 `src/app.js`（`examiner`、`examiner-run`）；入口卡在 `src/scenario.js` 实操营首页；样式在 `styles.css` 末尾 `/* AI examiner */` 段。

---

## 4. 模型通道（实测事实，2026-10-11）

主通道 **cc-vibe**（用户包月）：`base_url=https://cc-vibe.com`，`x-api-key`，Anthropic 原生 `/v1/messages`。目录 13 个全是 Claude（Opus 5.5 / Sonnet 5.5 / Fable 5.1 / Haiku 4.5…）。

| 能力 | 结果 | 设计后果 |
|---|---|---|
| tool_use + `strict: true` | ✅ 透传，枚举约束生效 | **所有结构化输出走 tool 定义** |
| `output_config.format` | ❌ 被剥 | 不用 |
| 对话中途 `role: system` | ❌ 被丢 | 引擎指令以 `[ENGINE] …` 前缀写进 user 轮 |
| 流式 SSE | ✅ | 未来语音边生成边念可用 |
| 长系统提示（5.5K token） | ✅ 不截断 | 剧本放 system |
| prompt caching 账单字段 | ⚠️ 数字不反映我们的内容 | 包月，不关心 |
| 身份注入 | ⚠️ 中转站注入 Claude Code 身份；Haiku 曾拒绝扮演考官；Opus 5.5 守得住 | 提示词写"运行模拟层"而非"假装是考官"；用 Opus 5.5 |
| 模型自编 | ⚠️ 会报没给的时间、多报体征分量 | **体征和时间由引擎拼句**；系统提示禁止模型说体征数值和时间 |
| 速度 | 每轮约 17 秒（Opus 5.5，effort 默认 medium） | 语音场景偏慢；待试 `output_config.effort: low`（可能被剥） |

备用通道：官方 Anthropic API（`ANTHROPIC_API_KEY` 存在即启用，`llm.CHANNELS` 顺序）。

Key 只放环境变量（`CCVIBE_API_KEY`），**永远不写进文件和 git**。

---

### 4.1 额度（2026-10-12 实测踩坑）
- cc-vibe「包月」**有每日上限**：一次 36 场×两级别的完美考生全量（约 72 局 × 30 次调用 ≈ 2,200 次）再加前几轮，当天打到 403 `daily usage limit exceeded`。
- **当前 key（…4ec8）也是星轨生产的主 key**——测试把它打满，星轨当天只能走备 key / lingkeai。**再跑全量前先跟用户确认用哪把 key**；上线考官也应该用独立 key。
- 省额度：先用 `tools/offline_detect.py <id>`（不调模型）查引擎识别；只复跑失败的场次（`--dump` 存事件离线分析）。

## 5. 剧本（Simulation Sheet）

完整字段见 `SHEET-SCHEMA.md`。核心思想：**剧本是模型能知道的全部事实**；不在剧本里的，模型必须说 "No further information available"。

关键字段：
- `expected[]`：从场景复制的期望动作（itemId / weight / phase / licence / actionEn / triggers），引擎自动编号 `E01…`；**权重不要改**。
- `vitalsSets[]`：结构化体征（pulse.rate/rhythm/strength，resp.rate/depth/character …），带 `unlock` 条件（`always | elapsedMs | afterEvent(+count) | anyOf | allOf`）。**模型每轮只看到当前解锁的那一组**，数值由引擎播报。
- `stateChanges[]`：条件（`elapsedMs` / `missingEvent` / `afterEvent`）→ 考官台词 + `vitalsPatch`（触发后覆盖体征）。
- `specialEvents[]`：场景专属的"坏事"（松止血带、让患者走路…），模型可报告，规则可引用。
- `drugs[]`：可给的药（key / 别名 / 剂量 / licence）。事件名 `drug:<key>`。
- `majorMoves[]`：大动作（`move:<key>`），每次之后必须复评 ABC-I。
- `protocolRules[]`：引擎规则。`check ∈ {present, absent, ordered, max_count, before_each, within_after}`；`deduct.errorEn` **必须是 rubric.json 原句**（验收脚本逐字核对）。
- `painManagement`：附录 A 止痛逻辑的声明（引擎内置实现）。
- `notificationFacts / handoffFacts / pcrFacts`：收尾评审的对照事实。

### 5.1 生产管线（已跑通，用于剩余 33 场）

```
python examiner-server/tools/build_skeleton.py <id>        # 骨架
→ 代理（Fable 或 Opus）填 sheets/<id>.json                   # 每填一组字段就写盘
→ python examiner-server/tools/verify_sheet.py <id>        # 五闸 PASS、untraced 数字逐个解释
→ 人工抽查：病史是否患者口吻、协议规则是否覆盖 criticalPitfalls、数字回源
→ 服务端自动列出（/api/examiner/scenarios 扫 sheets/ 目录）
```

代理提示词模板见本次会话记录（要点：读 SHEET-SCHEMA + 骨架 + rubric.json；只用骨架里 `_phaseScripts` 的原文转写；没写的给阴性答案不编阳性；errorEn 逐字复制；自跑验收到 PASS）。一个代理一份剧本约 17-19 万 token、10 分钟。

---

## 6. 一轮对话的生命周期（`POST /turn`）

1. 客户端发：`scenarioId, track, elapsedMs, text, log[], events[], fired[]`。
2. 服务端：解锁体征组（含已触发状态变化的 patch）→ 算到期的状态变化 → 拼 `[ENGINE] time | vitals set N | STATE CHANGE … | TIME IS UP …` 注记。
3. 重建消息：候选人每句 = user（带时间戳），考官/患者/搭档台词 = assistant 文本（**不回放 tool_use 块**，所以历史里没有悬空的 tool 调用）。
4. 调模型，要求调用 `examiner_turn` 工具：`say[] / events[] / flags[]`。不调工具则加一句 `[ENGINE] You must respond by calling …` 重试一次；仍失败或 `refusal` → 返回 "Please repeat that." 并打 flag。
5. `_normalize_events`：type→事件名（`drug:`/`move:`/special/`transport:`），过滤未知 key / eid。
6. `engine.merge_events`：**每个事件按 quote 定位到它真正出自的考生发言**（模型爱重报旧动作），同名同时刻的丢弃，体征 45 秒内重复的丢弃，已得分的 eid 不重复记。返回新事件 + 本轮新测的体征。
7. 体征：引擎用 `format_vital()` 按考生要的分量拼句（"Pulse: rate 92 — rate only."）；模型说出的体征数字行被 `_strip_vital_numbers` 删掉。
8. 返回 `say, events, fired, engineLines, flags`。客户端追加到 log/events，语音播报。

### 6.1 收尾（`POST /finish`）

1. 引擎先算一遍（知道哪些项已到顶档）。
2. 模型调 `closing_review`：通报/交接缺了哪些官方要素（"缺"=完全没提）、PCR 缺字段/与事实矛盾、`quality[]`（≤3 条，只能从 QUALITY_CATALOGUE 的官方原句里选，必须引用考生原话）。
3. 引擎 `score(..., closing, quality)` 出成绩表（见 §7）。
4. 模型调 `write_feedback`：考官口头反馈（陈述式，120-180 词）+ 教练复盘 EN/ZH。

---

## 7. 评分引擎规则（`engine.score`）

| 步骤 | 规则 | 官方依据 |
|---|---|---|
| 0 引擎自己的识别（不靠模型） | ① 剧本 `triggers` 原话 → 记该期望动作（初检类只在第一组完整体征之前算；体征项不靠原话记；通报/交接句不给分）；② 初检通用词（airway/breathing/pulse/RBS/skin/c-spine）→ 记该项名；③ 关键词兜底：装车/上担架（计划句、否定句不算）、RTC/非 RTC（"non-RTC"、条件句不算）、通报、交接、颈托、ABC-I 复评（可重复）；④ 给药兜底：说"giving X"或"X 剂量"即记，问句/否定/计划/病史/"PCP 可以给"/剂量换算不算 | 模型漏记好动作绝不能变成误判不及格 |
| 1 期望动作缺失 | 每个 `expected` 没有对应事件（eid；或同 itemId 且该项 <100、封顶类、或该项只有这一条动作）→ 按其 weight 扣；**协议/技能/转运类封顶 25**（`PRESENCE_CAP`）；**100 只给该项的核心初检动作**（同项第二条 100 动作、或非初检阶段的 100 动作，缺失封顶 15）；`overall-call-management / overall-patient-care / notification / hand-off / documentation / transport` 不按缺失扣；给药只算"药物相关"的协议动作已做 | 评分表各项"Fails to…" |
| 2 体征组计时 | 一组（BP+脉搏+呼吸）>3 分钟 → OCM 15；两组间隔：危重 >9 分钟 15 / 7-9 分钟 10，稳定 >19 / 17-19 | p.35 注 |
| 3 转运 | 无判定或判错 → 25；打包（`lift-to-cot` 与 `load` 取较早，即"上担架绑好=可装车"）超 15/30 分钟 → 25；剧本可设 `packagingFromEvent`（心跳骤停从 `state:rosc` 起算；没恢复自主循环就不判） | p.19 |
| 4 持续复评 | 每个 `move:*` 后 3 分钟内无 `ongoing-abc-i` → 15（场景结束前 60 秒内的动作豁免）；从未复评 → 15 | p.37 |
| 5 剧本规则 | `protocolRules` 逐条 | 剧本 |
| 6 附录 A | **两个级别相同**（口服对乙酰氨基酚/布洛芬镇痛属 EMR 范围，考纲 p.58/68 只有退热标 "PCP:"）：给了口服未给 Entonox 25；只给 Entonox 10；复位后才给 Entonox 100…；剧本 `oralsIndicated` 只列没禁忌的口服药（如抗凝 → 只列对乙酰氨基酚） | p.39 |
| 7 收尾 | 通报缺失 5（危重）/3；交接缺关键要素 3、缺 ≥5 项 5；~~PCR 未交 5、缺 ≥3 字段或矛盾 3、缺 1-2 字段 1~~（2026-12-08 起 PCR 不算分，见第 17 节） | p.38 |
| 8 模型主观项 | 只接受 rubric 原句 + 合法权重；不会抬高引擎已定档次 | |
| 汇总 | 每项取最高一档；系统问诊、体检各封顶 15；任一 100 → autofail（score 0，场景仍走完） | p.9, p.26-27 |

成绩表行：`{itemId, nameEn/Zh, section, weight, errorEn/Zh, evidence{t, quote}, source: engine|examiner-judgement}`。

---

## 8. 前端（`src/examiner.js`）

状态机 `run.phase: brief → live → pcr → result`，整个 `run` 存 `S.examinerRun`（刷新可续）；结束后进 `S.examinerHistory`。

- **brief**：派遣、器材、搭档、赛道提示、今日剩余场次；Begin 开始计时。
- **live**：40 分钟倒计时；判定 RTC 后出现打包倒计时；"距上次体征"变色（7/9 分钟）；对话气泡四色；输入框 + 🎤；"Hand-off done → end the call" 两步确认（PCR 选做，见第 17 节）。
- **语音**：`SpeechRecognition`（`en-CA`，非连续，一句一次）；识别稿进输入框，**3 秒倒计时后自动发送，点输入框即取消**（给改错的机会）；`speechSynthesis` 念考官/患者/搭档台词（患者音调低、搭档高）；考生开口时打断朗读。无麦克风的浏览器自动隐藏 🎤。
- **pcr**：选做、不算分；「跳过」大按钮；5 分钟倒计时、9 个字段、到时自动提交。
- **result**：总分/PASS/FAIL/自动不及格横幅；按 section 分组的扣分表（官方原句 EN+ZH、证据原话+时间、"考官判断"标签）；时间线；考官口头反馈（可朗读）；教练复盘（折叠，明确标注真实考试没有）。
- API 地址：localhost 开发指向 `http://localhost:8787`，生产指向 `https://bcprep-examiner.onrender.com`（部署后若域名不同，改 `examiner.js` 顶部或在浏览器 `localStorage.setItem('bcprep2.examinerApi', url)` 覆盖）。

---

## 9. 测试

- 单元：`python -m pytest -q examiner-server/tests/test_engine.py`（用绝对路径，cwd 在 Windows 下不稳）。现 39 个用例（2026-10-11），最早 12 个：完美脚本 100 分、EMR 忽略 PCP 项、漏颈椎自动不及格、体征超时与大间隔、RTC 打包超时/分级错、动作后未复评、附录 A、收尾扣分、主观项只认原句、"rate only"、事件去重、协议缺失封顶。
- 端到端：`python examiner-server/tools/e2e_candidate.py md-02 pcp`（本地服务需先起：`$env:CCVIBE_API_KEY='…'; uvicorn main:app --port 8787`）。第一次跑发现并修掉了 3 个真问题：模型重报旧事件（→ `merge_events`）、"没口述上限"被当 100（→ `PRESENCE_CAP`）、收尾评审把"不完整"当"缺失"（→ 提示词）。
- 浏览器：本地 `.claude/launch.json` 的 `bcprep` 预览（端口 8765），已验证 hub → brief → live（一轮真实对话）→ 两步确认 → PCR → result。

- 完美考生验收：`python examiner-server/tools/e2e_synthetic.py <ids…> --track both`：按剧本自己的期望动作（动作原文 + 第一条 trigger，每句 3 个）生成考生，过线 ≥80 且无自动不及格。新剧本必须过这一关；可开 4 个进程并行（不同剧本）。
- 干净基线：`e2e_candidate.py md-02:clean pcp` 须 ≥85（现 100）；故意缺陷版 `e2e_candidate.py md-02 pcp` 须不及格且扣到埋的缺陷（现 32 分）。

**每次改引擎或提示词后，这几样都要跑。**

---

## 10. 部署（2026-10-12 已上线）

- 前端：GitHub Pages，`git push origin main` 即部署（只在用户说推时）。线上 v23 / DATA_V 19。
- 考官服务：Render Blueprint **bcprep-examiner**（Starter 付费常驻，约 7 美元/月），读本仓库 `examiner-server/render.yaml`，
  地址 `https://bcprep-examiner.onrender.com`（与 `src/examiner.js` 的 API 常量一致）。推到 main 会自动同步重新部署。
- 密钥只在 Render Dashboard 的环境变量里：`CCVIBE_API_KEY`（主，…4ec8，与星轨共用）+ `CCVIBE_BACKUP_KEY`（备，…1eee）。
  主 key 报日额度用完会自动切备 key 30 分钟。**绝不写进 yaml / 代码 / git。**
- 自查：`GET /health` 应返回 `channels: ["cc-vibe","cc-vibe-backup"]` 和 46 个剧本；每台设备每天 4 场（`EXAMINER_DAILY_CAP`）。
- `e2e_synthetic.py` 2026-10-27 改了两处合成考生的说法：已经用「干净给药句」给过的药，不再照念含该药的期望动作原文（两句相隔 >150 s 会被算成第二剂，触发 max_count 规则）；期望动作里写「en route」的项目和这类药（静脉补液等，镇痛药除外）放到装车之后说（否则 RTC 15 分钟打包超时）。
- 本地跑 `e2e_synthetic.py` 时要把这个上限放开（`EXAMINER_DAILY_CAP=1000`），否则测试工具的固定设备号跑 4 局后全部 429。

---

## 11. 已知问题与待办（按优先级）

### P1 收尾（接手先做）
- [x] E2E 五轮迭代已做完（2026-10-11）：事件不再重报（277→51）、体征不重复播报（55→14 行）、协议缺失封顶 25/口述类 15、同句三项体征算一组、动作同句复评算数、打包/RTC/通报/交接关键词兜底、交接"缺失"以考生原话+剧本事实为准、被原话否定的主观扣分剔除（`finalize_closing`）、规则行与"没做"行同分时取规则行、给药即视为协议已启动。第五轮：17 轮 149 秒、51 事件、得分 2 且无自动不及格，剩余扣分全部是脚本故意留的缺陷。
- [x] 干净 E2E 基线 `md-02:clean`（100 分）。
- [ ] 教练复盘偶尔编造不存在的协议要求（例："给 ASA 前必须测血糖"）；已在提示词里限制为只谈评分表里的项，若仍出现改为把 `expected[].actionEn` 清单显式传给反馈调用并要求逐条引用。
- [x] 模型漏记明显动作 → 引擎按剧本 `triggers` 原话自己记（§7 第 0 行）。
- [x] 模型不该判的事改回引擎判（2026-10-12）：「给药先于基线体征」看时间戳；考生显式说的体征（"repeat vitals: BP, pulse…"）引擎自己记并报数；模型自己的主观扣分封顶 15；坏事证据必须是考生原话；转运分级必须是考生原话里的无条件陈述。
- [x] 考官只给发现、不下诊断、不追问、不纠正（提示词 + 删剧本里 "this is shock" 这类结论句）。
- [x] 完美考生全量（2026-10-12）：36 场 × 两级别 72 局全部通过（第三轮 42 + 补跑 30）；剩下零星 10–15 分扣分多为模型主观项或测试脚本本身的问题。
- [ ] 模型回话里的 "Noted." 过多；患者答史一次吐六个问题的答案（真实患者会一个个答）。提示词微调。
- [x] 速度实测（`tools/speed_probe.py`，2026-10-11）：Opus 5.5 每轮约 9 秒，effort default 和 low 一样（cc-vibe 多半剥掉了 effort）；**Sonnet 5.5 反而慢（20-22 秒）且无视"只报最新一句"把全部旧动作重报**——结论：逐轮也用 Opus 5.5，不换 Sonnet。延迟主要来自输出 token（约 450）；下一步可做：`events[].key` 改为可选以减少输出、或流式（`eager_input_streaming`）边生成边播报 `say`。
- [ ] 收尾评审偶尔把"PCR 漏了一个细节"报成 mismatch（应为 1% 轻微缺陷而非 3% 矛盾）；已在提示词里写明，若仍出现改为引擎只接受含 "vs" 对比的条目。

### 用户已拍板的口径（2026-10-11）
- **场景权重与官方评分手册冲突时，按官方**：tr-03「未查出口伤」= rapid-body-survey 10%（不是 100）；tr-07「未上骨盆带」= fracture management 25%（不是 RBS 100）。练习模式的 `data/practical/scenarios.json` 同步改了。
- **tr-02 要上骨盆带**：考纲 p.24「高风险机制 + 任一条（心率 >100 等）」即适应证，不要求骨盆不稳定；该车祸为驾驶侧 T 字撞击、乘员侧凹进 0.4 m（p.7 高风险），心率 124 → 适应证成立。新增期望动作「打包前上骨盆带、不翻身」fracture management 25%。
- **意识改变 = 不稳定**（考纲 p.7）：md-07、md-08 场景写的是非 RTC，用 `acceptedPriorities` 两种分级都接受，打包时限跟考生选的分级走。以后遇到场景与考纲 p.7 冲突的，一律这样处理。

### 按官方改了、待用户确认的口径（2026-10-11）
- **口服对乙酰氨基酚、布洛芬镇痛属 EMR 范围**：考纲（2026-06-15 版）p.58/p.68 两药的镇痛用法都没有 "PCP:" 标记，只有退热（Pyrexia）标 "PCP:"；EMR 专属场景原文也这么写。所以：tr-05/tr-08 删掉"EMR 给口服药=100"的守卫；附录 A 两级别同样适用；练习模式 `scenarios.json` 里 tr-01/05/08 的"EMR 仅 Entonox"同步改正（中英文）。
- **两组体征间隔**：评分标准 p.35 把危重 7-8 分钟、稳定 17-18 分钟定为"中度延误"，考纲 p.27 写"vital signs q 5 minutes"。20 场 EMR 专属场景原文把 7-8 / 17-18 当成目标（考生照做会被扣 10%），已改成"5-6 分钟内 / 15 分钟内"（中英文共 86 处）。

### P2 内容
- [x] 2026-10-27 第二批 10 场（`scenarios-2.json`，两级别通用：气道异物→骤停、肺水肿/CPAP、呕吐脱水+补液、儿童 commotio cordis、儿童过敏性休克、髋后脱位、腹部内脏外露、连枷胸、脊髓损伤低血压、孕 32 周车祸）：每条期望动作都标了考纲页（`guidelinePages`），剧本由 Sonnet 代理按 AUTHORING.md 写、`verify_sheet.py` 全 PASS，合成考生两级别验收见下方。
- [x] 36 场剧本全部写完（通用 16 + EMR 专属 20，2026-10-11；EMR 专属 20 场由 7 个 Opus 代理并行写，每代理 2-3 份约 40 万 token / 25-35 分钟）。
- [x] 考试日模考（1 内科 + 1 创伤）。
- [ ] 结果页"和自评模式对比"、错题趋势。

### P3 打磨
- [ ] 语音：流式 TTS（边生成边念）；更自然的声线；安卓 Chrome 长句识别截断问题观察。
- [ ] 考官风格参数（严格/中性）。
- [ ] 日限额改持久化（Render 重启会清零内存计数；可用 Render 的磁盘或 SQLite）。
- [ ] `/finish` 两次模型调用合并成一次（减半延迟）。

### 不做
- 摄像头动作识别；中文考试；付费；考中提示按钮；让模型自由打分。

---

## 12. 验收标准（P1 对外可用的定义）

1. 3 个考站任一场：开考 → 20+ 轮对话 → PCR → 成绩表，全程无 5xx、无 "Please repeat that." 连续两次。
2. 金标准脚本（`e2e_candidate.py` 的 md-02 脚本）得分在 60-80 之间且扣分项全部可解释（它故意有打包超时、未做 FE/体检、交接自相矛盾）。
3. 手机 Chrome：语音一句话 → 3 秒后自动发送 → 听到考官回复。
4. 同一设备第 5 场返回 429 并有中文提示。

---

## 13. 本次会话留下的痕迹（供对照）

- 本地提交记录：`git log --oneline` 看 `LOCAL ONLY` 标记的提交。
- 临时文件：`C:\Users\Firefoxy\AppData\Local\Temp\claude\D--Claude\<session>\scratchpad\`（E2E 输出、补丁脚本）。
- 用户记忆文件：`C:\Users\Firefoxy\.claude\projects\D--Claude\memory\nancy-quiz-web-project.md`、`astro-llm-channel.md`（cc-vibe 实测脾气）。

---

## 14. 2026-12-07 语音考生大修（她的投诉：「听不懂、语音打字错、乱说话、明明做了却扣分」）

**先用脚本复现再改**：`tools/e2e_voice.py`（三套脚本：`md-02-voice` 轻口音、`md-02-heavy` 重口音且全流程做对、`tr-08-heavy` 创伤）。脚本里的话就是手机语音识别实际交出来的样子：没标点、医学词听错、一句话切成几段。**以后改考官，先跑这三套。** 用法：`python tools/e2e_voice.py md-02-heavy --pace 5`（`--pace` 是每句间隔秒数，模拟真人节奏）。

**实测到的根因（都已修）：**

| 现象 | 根因 | 修法 |
|---|---|---|
| 说了的话没被听到 | 她每停顿 1.7 秒，麦克风就关掉，等考官回复（3–15 秒）+ 念完才重开。这期间说的全丢 | 前端：麦克风在考官「想」的时候一直开着，说的话进队列，上一句答完后合并发出；只有考官出声时才关麦（`conv.queue` / `pump()` / `waitForPause()`） |
| 追问同一个体征没反应（"is it strong and regular"） | 45 秒内同一体征去重，连回答也一起丢了 | `merge_events(..., respeak=)`：不重复记，但照样回答 |
| 问了一句禁忌症就被记成「已给药」，真给药那句反而没记；念核对项被记成「没 prime」 | 模型一句一句判，片段里看不到全貌 | `guard_model_events`：给药必须本句有给药动词/剂量且不是问句；「没做某事」类的特殊事件（key 含 not/without/left…）比赛中不收 |
| 交接报告分几句说，被判「缺初始体征/用药/过敏…」 | 收尾模型只看了第一句 | `report_chain` / `reports_by_kind`：把一份报告的所有句子拼起来再判；她明明说了的要素由 `closing_sanity` 兜底；模型说「没交接」但记录里有，按有算。**报告从哪句开始**只认明确的词（radio hospital / hand over / my report…）；**后面哪几句还算报告**由比赛中的模型逐句判断（每句的 `got` 里有 notification / hand-off-report 就是），模型没表态才用关键词兜底 |
| "radial pulse" 听成 "radio pause"，被当成电台通报开头，后面几句全没记分 | 关键词 `radio` 太宽 | `REPORT_RX` 里 radio 后面跟 pulse/pause 等不算；`asr_fix` 先把它改回 radial pulse；报告判断只看修正后的文字，不看麦克风原文 |
| "you hold the mask and breathe the Entonox" 没算给药 → 判 100% 不及格 | 给药只认固定动词表 | `drug_evidence(..., trusted=True)`：模型（比赛中或整场复核）说给了，这句又点了药名、不是问句/拒绝/报告/念核对项，就算给；引擎自己判才要求动词或剂量 |
| 交接时念到 "pulse 96"，考官又报一遍脉搏 | 报告里的数值被当成测量 | 报告链里的句子不测体征、不记给药；`states_value` |
| 考官说 "There's no temperature in this scenario" | 剧本没写的体征 | 没写就给正常值（36.8 C / 5.6 mmol/L） |
| 病人对是非题答 "I don't know"；考官反复 "What are you assessing?"；同一句话说两遍；说出剂量；没到时间说 "Time. The scenario is over." | 提示词 + 模型随机性 | 新提示词（`prompts.EXAMINER_RULES`）+ 服务器硬过滤：考官的话里有剂量 → 删；没到 40 分钟说结束 → 删；引擎已报的体征模型再说 → 删 |
| 收尾模型乱挑「质量扣分」（如她测了 BP 却判「没测 BP」） | 模型凭印象 | `veto_quality`：凡是「没做 / 没说」类的条目、体征类条目一律不收，最多 2 条 |

**新增的一道保险——整场复核（`/finish` 里的 audit）**：打分前把整场对话交给模型从头再读一遍（`prompts.AUDIT_SYSTEM`），输出：漏记的动作（带原话）、真正给药的时刻、特殊事件到底有没有发生、漏记的搬运、转运分级。`engine.apply_audit` 逐条核对「这句话她确实说过」才采纳，然后才打分。结果随 `/finish` 返回 `audit.notes`，前端在成绩页显示「整场复核：补记 / 撤销」。

**语音识别纠错**：模型每句返回 `heard`（它读成了什么），引擎的关键词检测同时跑「原文修正版（`asr_fix` 词表）」和 `heard` 两份；`own_words` 防止 `heard` 把前几句也带进来。前端把 `heard` 存在这句话的 `und` 字段里随 log 发回。

**速度（2026-12-07 实测）**：
- 中转线路**按 key 限速**：备用 key 连续答约 20 句后，之后每句排队 10–50 秒，要歇几分钟才恢复；主 key 同时不受影响（实测连续 80 句都是 3 秒）。和提示词大小、模型（Opus/Sonnet）无关。
- `llm.py`：两把 key 轮流；哪把超过 7 秒就歇 150 秒（连续慢则翻倍，最多 15 分钟）；一句等了 5 秒还没回，同时问另一把，谁先回用谁。
- 只问体征的句子（"pulse"、"b p again"、"second set of vitals…"）引擎直接回答，不调模型（`pure_vitals_request`）。
- 每句发给模型的内容从约 37k 字符减到约 21k（不再带 60 条 expected 的全表，只带场景专属的 checklist；历史只带最近 40 行）。

**前端新增**：每句话下面显示「考官听成：…」和「✓ 记到了什么」（练习用，可关；模考里不显示）。真考官不会给这个，但她的核心痛点是「不知道它到底记没记」。

**没做的**：服务器端语音识别（中转没有语音模型；浏览器识别 + 模型纠错目前够用）；病史问答走引擎直答（现在仍走模型，3 秒）。

**已知取舍**：md-02 的状态变化 `bp-drops-after-unchecked-nitro` 靠特殊事件 `nitro-without-bp-check` 触发，这是「没做某事」类事件，比赛中不再收，所以这段剧情（没测 BP 就给硝酸甘油 → 病人头晕、BP 掉到 96/60）现场不会再演；扣分不受影响（规则 `bp-before-each-nitro` 由引擎按时间戳判）。全库 46 张剧本只有这一处依赖这类事件。
**没重跑的**：`e2e_synthetic.py` 全量（46 场 × 两级别，约 2000 次调用，会打满日额度）这次没跑；只跑了 md-02 两套基准（规范 97 分通过 / 故意犯错 51 分不及格）和三套语音脚本。下次有额度时抽几场跑一下。


## 15. 2026-12-07 第二轮（v98）：把语音考生铺到 7 个站，逐条查「冤枉」和「乱说话」

她看完 v97 的报告回了一句「do better then push」。v97 只在 2 个站上用手写语音脚本验证过，这一轮把验证面铺开，再修掉铺开后暴露的问题。

### 新工具（以后改考官，先跑这些）

- `tools/voice_gen.py <站> [pcp|emr]`：调一次模型，给任意一站写一份「全流程做对的语音考生」台词，存到 `tools/voice_scripts/<站>-<级别>.json`。
  台词是手机语音识别交出来的样子（没标点、医学词听错、一句话切成 130–220 个短句），**每句都标了它在做 checklist 的哪一项（`does`）**。
  已生成 7 份：md-01 过敏、md-03 低血糖（病人昏迷，病史靠护工）、md-04 阿片过量、md-05 COPD+CPAP、md-06 中风（病人失语）、tr-02 腹部创伤休克、tr-04 断肢止血带+TXA。
- `tools/e2e_voice.py gen:<站> --pace 3`：跑这份台词，结尾多一段 **FAIRNESS**：凡是「台词明明做了、成绩单却按没做扣分」的条目逐条列出（`UNFAIR`），其余扣分列在 `OTHER DEDUCTIONS TO REVIEW` 里人工看。
  `--merge 3`：把 8 秒内连着说的 3 句并成一句发（模拟她在考官「想」的时候接着说，页面会合并发送）。
- `md-02-we`：md-02-heavy 的变体，给药说成「we give ...」，第二喷只说「second spray under the tongue」。

### 这一轮查出来并修掉的

| 现象（都是实测到的） | 根因 | 修法 |
|---|---|---|
| 病人昏迷 / 失语的站，问病史一连 9 句没人回答（md-03），问用药没回答（md-06） | **v97 自己加的「考官不许说剂量」过滤太粗**：护工回答「She took her usual 18 units of insulin」「apixaban 5 milligrams」带剂量，整句被删 | `main._dose_leak`：只删「考官自己口吻、不是在回答提问、且说的是本站治疗用药」的剂量句；旁人转述病史（`Care aide: …` / `He says …`）、病人的话、回答提问的话一律不删 |
| 提问得到沉默（模型偶尔对问句返回空） | 模型随机性 | ① 提示词：A QUESTION ALWAYS GETS AN ANSWER；病人答不了时由知情的旁人答，不用考生点名问谁。② 兜底：问句（`_is_question`）没有任何回应时，带一句 ENGINE 提示再问一次模型，只取它说的话（flag `answered-on-retry`，那一句多等约 3 秒） |
| 用反问回答提问（"what is her breathing like" → "What are you looking for?"） | 提示词把「问句」和「光说部位」混在一起 | 提示词分开写；`clean()` 里对问句直接删掉这类反问，删空了走上面的重试 |
| **考生做对了，病人却被演成恶化**（md-05：问「面罩贴紧了吗」，考官答「贴得很好」，同一句却被记成 `cpap-applied-incorrectly`，剧情立刻让她意识下降，后面全乱） | 现场模型一句一句判「做错了」，会误判 | **现场记「错误动作」前要第二意见**：`_mistake_keys(sheet)`（规则里 absent / max_count 的特殊事件）被模型报出来时，另发一个小请求（`prompts.VERIFY_SYSTEM`，只看最近 12 行）确认；不确认就不记（flag `unconfirmed:<key>`），留给整场复核判。提示词也加了「问、检查、做对了，都不是错误」 |
| 「baseline vitals are complete」被当成又要了一组体征（考官把三项重报一遍，还多出一组假的体征时间） | 引擎关键词把 vitals 当请求 | `VITALS_DONE` |
| 「pulse is weak and very fast」这类复述，考官又报一遍脉搏 | 同上 | `reads_back()`：只是在描述这个体征（没有 what / check / take / again 等）就不算测量；只管 BP、脉搏、呼吸、SpO2 |
| 「sets now」（sats 听成 sets）没人理；模型把这句「修」成了「SpO2 is 96% now」 | 词表没有；模型的 `heard` 带进了考生没说的数值 | `ASR_FIXES` 加 sets→sats、peoples→pupils（单说）、see pap→CPAP、sal beauty mall、april tropium、glue gone、normal sailing→saline、500 m l→mL、tournament→tourniquet（只在 apply / put … 之后）；`own_words()`：原话里没有数字而 `heard` 里有，就不用这个 `heard` |
| **说了「normal saline running」「i give 500 ml bolus」「i run second 500 ml now」，生理盐水始终没记成已给 → −100 直接不及格**（tr-02；全库 27 个站有生理盐水） | 给药只认药名；「bolus / fluid / 500 mL」不是药名，「running」不是给药动词 | `names_drug(..., weak=True)` + `WEAK_ALIASES`：考官（现场或复核）说给了时，考生自己的叫法也算（bolus / fluid / 500 mL = 盐水；spray under the tongue = 硝酸甘油；puffs = 沙丁胺醇…），前提是同一句里没点别的药。整场复核另加「上下文」：这句有给药动词或剂量、且前 2 分钟内点过这个药名，也算。提示词写明这些说法就是给药 |
| 「we give ASA 160 now」不算给药（复核会把它撤掉 → −100） | `NOT_GIVING` 里有 `we give`（为了挡报告里的「we give asa and two nitro」） | `we give` 现在算给药；报告靠报告链识别：`apply_audit(..., report_ts=)` 报告链上的句子不记药；`_told_not_given()` 挡三种不是给药的 we give：对搭档说的计划（"we give epi here then load"）、报告句（带 ETA / years old）、治疗小结（列了夹板、敷料等，或两个以上 and） |
| 收尾模型挑的「质量扣分」把先后顺序看反（md-04：先开始 BVM 再接氧，被扣「先接氧再通气」−10） | 一个模型快速读全文 | `finish()`：每条质量扣分另发一个请求复核（`prompts.PICK_SYSTEM`），不成立就撤，并写进「整场复核」卡片 |
| 整场复核补记过宽（「按胸腹」补成查了背部，「看腿肿不肿」补成查了手臂，「疼痛放射吗」补成心血管问诊） | 复核模型「宁宽」 | `AUDIT_NEEDS`：pe-* / fe-* 的补记，那句话必须提到对应部位 / 系统的词 |
| 备用 key 白烧余额 | 查 `GET https://cc-vibe.com/v1/usage` 才知道：主 key 是每日 200 刀的包月额度（有缓存读取，约 0.02 一句）；备用 key 是按量扣余额、3 倍价、没有缓存读取（约 0.14 一句）。v97 让两把轮流 = 一半请求走贵的那把 | `llm.py` 重写成最简单的顺序失效切换：主 key 一直用；备用 key 只在主 key **确实不可用**（鉴权失败 / 当日额度用完 / 5xx / 连不上）时接手。**不轮流、不「慢了就同时问另一把」**——实测一旦对备用 key 抢答，备用 key 上排队的请求会把主 key 的回答从 3 秒拖到 10–25 秒（只用主 key 时，7 个站同时跑、一天 2000 多次请求都稳定在 3 秒左右） |
| 麦克风循环 | 语音服务拒绝 / 麦克风被别的 app 占用时，`onend` 立刻重启，无限循环 | 前端：一开就死（1.2 秒内、没听到任何东西）连续 4 次就停下来，提示点 🎤 重试或打字；之间退避 0.5 / 1 / 1.5 秒 |
| 现场 pe-* 靠剧本关键词在「快速体查」那句里被记上（"rapid body survey: chest, abdomen, legs, arms, back" 一句拿到四个查体分） | 规则「快速体查不算二次查体」只管了模型报的事件，没管引擎自己的关键词 | `turn()`：这一句有 rapid-body-survey 就不记任何 pe-*；`apply_audit` 同理 |
| 质量扣分的第二意见也会凭印象同意（tr-04：断肢保存做得和评分表一模一样，被两个读者一起扣「有一处错误」−10） | 第二位读者没看评分表 | `PICK_SYSTEM` + `pick_tool()`：把本站评分表里这一项的要求（protocols / skill-drug-admin 还带上每种药的给法）一起给它，**必须用一句话说出具体错在哪**，说不出就不扣 |

### 结果（都是「全流程做对」的语音考生，`--pace 3`）

| 站 | v97 代码 | v98 代码 |
|---|---|---|
| md-01 过敏（145 句） | 100 | 合并句模式（66 句）85：唯一扣分是台词把问句和「未卜先知」的数值并在一句里（"pulse. 118 stronger and regular"），真人说不出来 |
| md-03 低血糖（185 句，病人昏迷） | 100，但 9 个提问没回答 | 100，提问都有回答 |
| md-04 阿片过量（150 句） | — | 95：−5 是台词确实没问「全身状况」（生成器把一句问胸痛的标成了它） |
| md-05 COPD（197 句） | 90，且剧情被误判带歪（病人被演成恶化） | 剧情不再被带歪；跑了两遍 100 / 90（90 那遍扣的是台词两组体征正好隔 7 分钟，卡在线上） |
| md-06 中风（133 句，病人失语） | 100，3 个提问没回答 | 100，提问都有回答 |
| tr-02 腹部创伤（216 句） | — | 第一遍 **0（自动不及格：盐水没记上）** → 修后整站重跑 100 |
| tr-04 断肢（171 句） | 100 | 合并句模式（58 句）100 |
| md-02-heavy / md-02-we | 80 | 80 / 80（扣的是台词真没做的：两组体征隔 9 分钟、没交 PCR） |
| tr-08-heavy | 92 | 89（两份报告里体征只说 normal、没报数字，各扣 3；没交 PCR 扣 5） |
| md-02-voice（故意漏功能问诊 / 背和手臂查体 / prime / PCR） | 23 | 58，逐条都是它漏的 |
| 基准：规范考生 / 故意犯错 | 97 / 51 | 100 / 54（仍不及格。和 v97 比：不再把「让搭档去拿担架椅」当成一次搬运多扣 15；改为如实扣它没做的二次查体 15） |

7 个站的 FAIRNESS 段全部是 `0 unfair presence deductions`。延迟：中位 3.2–3.4 秒，p90 约 4 秒（合并句 4–5 秒）；7 套同时跑也不排队。
前端在预览里用假麦克风对本地考官实测：昏迷病人站问「did she take insulin today what time and how much」得到护工带剂量的回答；麦克风连续秒断 4 次后停下并提示，点 🎤 恢复。

### 还没做 / 已知

- **真手机麦克风没测过**（安卓 Chrome 每次重启识别会「叮」一声，这是浏览器行为，改不了）。
- 46 站全量 `e2e_synthetic.py` 没重跑。有额度时优先给没覆盖到的站各生成一份语音台词跑一遍（每站约 150–200 次调用，主 key 上约 3–4 美元额度）。
- 生成的台词会「未卜先知」地复述数值（生成器看得到剧本），真人不会这样；这类句子只当压力测试，不代表真实对话。
- 主 key 的 `/v1/usage` 里 `subscription.expires_at` 是 2026-12-09 02:05（北京时间），和每周窗口对不上，可能只是每日窗口的重置时间，也可能是月卡到期——需要她在 cc-vibe 后台确认。


## 16. 2026-12-07 第三轮（v99）：剩下 17 个 PCP 站 + 「要符合真人」

她的话：「把剩下 17 个 PCP 站也跑一遍继续查好好查。要符合真人」。（17 站 = md-07…md-13、tr-01、tr-03、tr-05…tr-07、tr-09…tr-13；其中 md-12、md-13 是儿童。）

### 新工具：`tools/voice_human.py`——像人一样的考生

第 15 节的台词是「照稿念」：生成器看得到剧本，句子不会随考官的回答变。这次的考生**每一句都由模型现场决定**：
- 只知道派遣信息和对话里听到的东西（不给它病人资料），听到数字会复述、没听到回答会换个说法再问、被问「你在找什么」会具体回答、会犹豫改口；
- 说出来的话仍是手机语音识别的样子（二语、没标点、医学词听错）；
- **按真实节奏计时**：说话时间（2.3 词/秒）+ 每句结束的停顿（2–2.8 秒）+ 考官实际的思考时间 + 考官念答案的时间；
- 每句自己标注「这句在做清单上的哪一项」，结尾列出：成绩单、FAIRNESS（标了却被扣的）、**考生自己的抱怨**（考官上一句哪里不对）、没得到回答的提问、时间去向。
用法：`python tools/voice_human.py <站> pcp --held --max-lines 215 --dump x.json`（`--held` = 按 v99 页面的时钟算；不加 = 按 v98 的墙上时钟算）。每句约 2 次模型调用，一站约 3 美元额度、25 分钟。

### 最大的发现：时间类扣分是系统造成的

同一个认真做完的考生，v98 时钟下 md-10 只得 **52 分不及格**：整场 27 分钟，其中「每句话后等 2–3 秒才发送」5.7 分钟 + 「考官每句想 3 秒」4.0 分钟，近 10 分钟不是她的；于是「15 分钟内装车」「两组体征间隔」「40 分钟」全部超时。面对面考试里考官是立刻回答的。
**修法（前端 `elapsed()`）**：考试时钟从「她说完最后一个词」起停住，到考官的回答到达为止；取语音的等待也停。停掉的时间存 `run.heldMs`（记录里显示）。页面上所有时钟（40 分钟、装车倒计时、距上次体征）都走这个时钟。预览里实测：34 秒墙上时间里 30 秒是等待，考试时钟只走 4 秒。
新时钟下同一站 100 分，整场 15–20 分钟。

### 这一轮查出来并修掉的（都有单元测试）

| 现象（真人式考生实测） | 修法 |
|---|---|
| 问皮肤弹性（"i check the skin turgor"），考官把皮肤颜色又报一遍 | `_strip_vital_lines`：模型自己那句只有在「带数值」或「和引擎那句用词重合」时才删；问的是这个体征的另一个细节时，用模型的回答，不重报 |
| "ok peoples equal and reactive"（复述）→ 考官又报一遍瞳孔 | 同一体征 45 秒内再次出现，只有这句是在**问**（问句 / what、check、again… / 纯体征请求）才重报 |
| "i need check your blood pressure" 被模型「修」成 blood sugar，还自己报了个 5.2 | `own_words`：原话点名的体征在 `heard` 里没了 → 不用这个 `heard`；提示词加一句 |
| 同一病人先报血糖 5.2、后报 5.6（剧本第二组体征没写血糖，引擎用了默认值） | `current_vitals_set`：后面的组没写的项，沿用前面组的值 |
| 「SpO2 94% on CPAP 7.5」但考生只开到 5；还没给氧就报「98% on 15 L NRB」 | `_spo2_now`：去掉 CPAP 压力数字；没给氧时只报室内空气那一段（或只报数字） |
| 考官在「复查 ABC」时自己编数字（"respiratory rate 24, SpO2 94%"），再问体征引擎报的是另一组 → 前后矛盾 | `_no_invented_figures`：考官模型的话里，体征数字只有剧本里有的、或对话里已出现过的才保留；提示词写明复查只用词不用数；"reassess … sats again" 由引擎报 |
| CPAP 是分几句开始的（"i start at 5 centimeters of water"、"mask on, good seal"），现场没记成给药 → 第二组体征一直不解锁 | `context_drug_events`：这句有该药的「自己的说法」+ 给药动词或数字，且 2 分钟内点过药名 → 现场就记；`WEAK_ALIASES` 加 cpap 的压力写法 |
| 计划被记成搬运："we preheat the ambulance before we load"、"get the scoop stretcher ready we load him fast"、"we need to get him on the cot now" → 之后没查 ABC 被扣 15，装车时间也被记错 | `move_is_plan()`：有 now / 口令 / "he is on the cot" 才算搬运本身（但带 need、before、if… 仍是计划）；ready、fast、soon 这类是计划。引擎关键词和模型报的搬运都过这一关（漏记由整场复核补，错记没人撤，所以宁漏勿错） |
| 「翻身」「翻回来」算两次大搬运；「抬上担架」13 秒后「装车」各要查一次 ABC | `score()`：同名搬运 3 分钟内算一次；任何两次搬运间隔不到 1 分钟算一个连续动作；一次复查即可（从第一下到最后一下之后 3 分钟内） |
| 到医院「搬到急诊床」「卸担架」被当成大搬运 | `MOVE_ARRIVAL_RX`；交接开始前 1 分钟之后的搬运不要求复查 |
| "i put my glove hand over it to seal it" 被当成交接报告（hand over） | `REPORT_RX` / `HANDOFF_RX` 的 hand over 排除 my / glove hand over it… |
| "now i do vital signs, what is your GCS" 只报了三项，没报 GCS | `vitals_events`：点了名的 GCS / 瞳孔 / 体温 / 血糖一起报 |
| 检查伤肢远端脉搏，考官报的是脉率 | `DISTAL_RX`：distal / pedal / CSM… 且没说 rate → 不当成脉搏体征，由模型按查体回答 |
| 病人（癫痫后）GCS 还是 11，却对答如流 | 每句的 ENGINE 提示里带上病人此刻的说话能力（按当前 GCS 的 V 分），让扮演和体征一致 |
| PCR「与实际不符」扣分大多是收尾模型看错或编的（"PCR 写了 104/72"，其实写的是对的 104/62；PCR 对了，却因为考生在电台口误被扣） | `finish()`：每条要第二位读者复核（`PCR_SYSTEM`），并且**必须能在 PCR 里和对话里逐字找到矛盾的两句**；病史 / 用药 / 体征类只认考官、病人、旁人说的话，不认考生自己的报告；字段「缺失」只在该字段真的为空时成立 |
| 整场复核自己也会新记「剂量错误」之类的错误动作（对乙酰氨基酚 1000 mg 明明在范围内） | 复核新增的「错误动作」同样要第二位读者拿着本站用药规定确认 |
| 烧伤站（tr-05）先冷却包扎、46 秒后给笑气 → −100 自动不及格 | 附录 A 的 100% 那条说的是「复位 / 骨折处理」。`painManagement.lateIsDetrimental: false`（tr-05）：其他疼痛操作之后才给镇痛不套这一条 |
| "any other health problems like asthma" 没算「总体健康」问诊 | `GENERAL_HEALTH_RX` 关键词直接记 fe-general-health；复核那边加 sleep / alcohol / meals |
| "give another 500 mL" 现场记了盐水，整场复核又把它撤了 | 现场记的给药，只有这句「明显不是给药」才撤（`trusted=True`） |
| `heard` 里有 "SpO2" 就被当成「模型加了数字」而作废 | 数字检查先去掉 SpO2 / D10W / O2 这类自带数字的词 |

### 结果

真人式考生（`voice_human.py`），每站 150–210 句。「第一遍」是修之前；带「旧时钟」的 6 站是按 v98 的墙上时钟跑的。

| 站 | 第一遍 | 修后（v99 时钟） | 修后剩下的扣分 |
|---|---|---|---|
| md-07 低体温 | 82（旧时钟；把「装车前先预热救护车」记成已装车 −15） | 98 | 报告少一项 |
| md-08 癫痫后 | 74（旧时钟） | 97（中间一遍 85，重新评分 100） | 交接没报用药 −3 |
| md-09 噎食 → 心跳骤停 | 74（旧时钟） | 95 | 句数上限内没说到交接 −5 |
| md-10 肺水肿 CPAP | **52 不及格**（旧时钟：装车超时 −25、体征间隔 −15） | 100、100 | — |
| md-11 脱水 | **49 不及格**（旧时钟） | 82 | 两组体征隔 7 分钟 −10；没说到交接 |
| md-12 儿童胸部撞击 | — | 97 | PCR 里 GCS 写错 −3（属实） |
| md-13 儿童过敏 | 70 | 重新评分 82 | 体征间隔 8 分钟 −10、没问总体健康 −5、PCR 血压写错 −3 |
| tr-01 梯子坠落 | 82（旧时钟） | 98 | 报告少一项 |
| tr-03 刺伤 | 80 | 重新评分 99 | — |
| tr-05 烫伤 | **0（自动不及格）** | 96 | PCR 血压写错 −3（属实） |
| tr-06 脑外伤 | 75 | 82、82 | 考生自己：体征间隔 10 分钟 −15 等 |
| tr-07 骨盆 | 71 | 97 | PCR 脉搏写错 −3（属实） |
| tr-09 髋脱位 | 76 | （没重跑） | 体征间隔 10 分钟 −15、没说到交接 −5；PCR −3 那条按后来的规则会撤 |
| tr-10 腹部刺伤 | 98 | — | 报告少一项 |
| tr-11 连枷胸 | 48 | 74 | 两遍考生都没真的给口服止痛药，只在报告里说给了 −25 |
| tr-12 脊髓损伤 | 49 | 87、79 | 只复查血压、没再量整组体征 −15；没问末次进食 −5 |
| tr-13 孕妇车祸 | 84 | 64 | 这一遍考生始终没说把病人抬上担架 / 装车 −25 |

修后的各遍里，「考生的抱怨」只剩剧本本身的设定（癫痫后 15 分钟才清醒、派遣阶段考官不出声），没有再出现答非所问或前后矛盾；FAIRNESS 段里剩下的 2 条是考生自己标错（把问进食标成问总体健康、把 LOI 理解成意识丧失）。

回归（最终代码）：规范基准 100（两遍）、故意犯错 54（不及格）、md-02-heavy 80、md-02-we 80、tr-08-heavy 91、md-02-voice 58（都是它故意漏的）、gen:md-03 100、gen:tr-02 90（现在如实扣「两组体征隔 7 分钟」：考官不再把一句 "i reassess now" 当成量了一整组体征）。引擎测试 89 个。

### 还没做 / 已知

- 真手机麦克风仍然没测。
- 真人式考生是模型扮的：它比真人啰嗦（每站 150–210 句），PCR 是它根据对话写的，会有它自己的笔误（被扣的 PCR 分大多属实）。它标的 `does` 只是它自己的看法。
- 20 个 emd-/etr- 站没跑。EMR 级别没跑。
- 剧本里按时间推进的病情（比如癫痫后 15 分钟才清醒）现在按「不含等待的时钟」走，和面对面考试一致；但如果她说得很快，会感觉病人「迟迟不醒」——这是剧本设定，不是错。

## 17. 2026-12-08：PCR 不再算分（选做）

站长原话：「取消 PCR 提交算分，有时候学生只想练习 scenario 本身」。

- **引擎**：`score()` 第 7 步不再给 `documentation` 扣任何分（没交、缺字段、与现场矛盾都不扣）。`documentation` 本来就在 `PRESENCE_EXEMPT` / `QUALITY_EXCLUDED` 里，所以也不会从「缺失动作」或模型判断那边扣回来。测试：`test_pcr_is_optional_and_never_scored`。
- **finish()**：没写 PCR 时不跑任何 PCR 复核；写了的照旧复核（第二位读者 + 两边逐字找到），结果放在 `closing.pcr`（`scored: false`、`missingFields`、`mismatches`），只当提示，不进评分表。
- **前端**：结束按钮改成 "Hand-off done → end the call"；时间到考官只说 "Time. The scenario is over."；PCR 页标「选做 · 不算分」，顶上一个大按钮「跳过 PCR，直接出成绩」（写了字就自动藏起来，免得误点丢掉），底下「交 PCR，出成绩」；5 分钟到点照旧自动交。成绩页和对话记录里多一张「你的 PCR」卡：空着的栏、和现场对不上的地方（标明不算分）。
- 模考（一内一创）也一样不算 PCR。
- 顺手修的两处：
  - 评语（feedback）那一次模型调用失败，以前会让整场打分 500；现在评分表照出，评语显示 "Feedback unavailable."。
  - cc-vibe 套餐到期时返回 **403 SUBSCRIPTION_NOT_FOUND**，以前每次调用都先白撞一次主 key；现在 403 和 401 一样把这个通道停 10 分钟，直接走备用 key。（2026-12-08 10:05 温哥华时间主 key 的月卡到期，就是这样发现的。）
