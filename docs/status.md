# 当前交接快照 · 2026-12-18

本页只保留当前事实、风险和下一步。后续更新替换对应段落。入口为根目录 `AGENTS.md`，历史实现见本地 Git。切换窗口先运行 `git status --short --branch` 和 `git log -4 --oneline`。

## 当前工作

- 仓库 `E:\work\performance-report-assistant-skill`，分支 `main`。本次在 `c2026f6` 基础上合并两项 Windows 大圆修复，覆盖双屏唤起时的前台核验和长回答复制后的标识校验。两项均已完成本机验收，原请求已取回，无待续取请求。
- 本次交付包含 GitHub `main` 和本机两处安装目录 `~/.claude/skills/performance-report-assistant`、`~/.codex/skills/performance-report-assistant`。核对版本时比较 `git rev-parse HEAD` 与 `git ls-remote origin refs/heads/main`，再对照同一检出的 `performance-report-assistant/` 逐一检查 29 个受版本管理文件的 SHA-256。本机备份在 `tmp/`，不入库。
- 现场授权仅限当次测试。新采集前确认提示词、用户在场、剪贴板覆盖和单次提交范围。遇退出码 75 保留原会话与标识，只按[采集说明](../performance-report-assistant/references/wecom-smart-summary-collector.md)在获准后续取，禁止自动重发。

## 12 月 18 日 Windows 大圆验收

### 双屏唤起和剪贴板预检

- 旧版在企微主窗口与大圆分屏时出现「企微授权窗口失去前台」。离线复现了首次读取空句柄直接退出的情况。原始诊断无法判定当时的确切原因。
- 快捷键或侧栏打开大圆时，允许在出现候选之前被动等待短暂的空前台句柄。等待中不读取页面或发送输入。目标须唯一，窗口连续稳定至少 250 毫秒。外部应用、归属未知、窗口歧义或确认后再次失焦仍停止。`entry_foreground` 记录脱敏分类与耗时。
- 从 Claude 安装目录直接运行 `--entry-only --assistant-hotkey shift-alt-d`，复用已有窗口和快捷键唤起两种入口均通过。保留原双屏布局，快捷键唤起后用 328 毫秒确认稳定，实测未出现空句柄。详见[入口验收记录](tasks/2026-12-18-wecom-assistant-foreground.md)。
- 新 `draft` 和 `collect` 在窗口操作前预检剪贴板格式，粘贴前再次复核。真机对含 HTML 的剪贴板按预期停止，未覆盖、未提交。准备好纯文本后，固定短句测试经新建、回读、单次提交、等待、复制及首尾标识核对，退出 0。

### 长回答复制与原会话续取

- 一次真实长回答已提交并生成，唯一尾标及工具栏均已确认，点击复制后退出 75。复制文本第一行是 `## 采集标识`，下一非空行才是原编号。旧版在离线新请求和续取中均复现失败。
- Windows 视觉路径允许开头单个指定标题和分隔空行，随后整行编号必须逐字一致。仍核对剪贴板变化、末行结束标识和非空正文。拒绝前言、错号、重复编号、缺尾和夹带其他请求。新提示词要求第一行只写编号。
- 从 Claude 安装目录按原周期和原编号使用 `--windows-visual collect --resume-fingerprint <原编号> --resume-activate --stable-seconds 5`。仅置前原会话并滚动 36 格，确认唯一尾标和复制工具栏。进程退出 0，去掉标题和尾标后的完整回答与标准输出逐字相符。未新建、未输入、未重发，未落盘保存正文或截图。
- 新提示词使用真实 OCR 和模拟桌面回放，未为复测再提交真实请求。真机验收只验证采集行为，不能保证聊天检索完整性或周报事实准确性。

## 12 月 16 日交付基线

- 当日从 `140f205` 起分四批提交。前三批为 `f92acc0`（窗口与导航校验）、`5cad4dd`（草稿核验、长回答和续取）、`a1c0626`（`tests/windows_visual_roundtrip.py` 离线回放）。第四批 `c2026f6` 更新使用指南和本页验收记录。
- 已同步到 `~/.claude/skills/performance-report-assistant` 和 `~/.codex/skills/performance-report-assistant`，每处均对照仓库复核 29 个文件的 SHA-256。保留两处额外旧文件，初次替换前备份在 `tmp/skill-backup-20261216-102756/`，后续修复前按批次备份在同级时间戳目录，均不入 Git。已从两个安装路径直接运行脚本，未验证新开宿主会话的自然语言触发。
- 采集规则见 [企微采集说明](../performance-report-assistant/references/wecom-smart-summary-collector.md)。报告访谈和预览见 [SKILL.md](../performance-report-assistant/SKILL.md)。旧报告、测试回答和诊断不进入新周期证据。

## 已核实的真机范围

| 环境 | 通过的步骤 | 尚未通过或未测 |
| --- | --- | --- |
| Windows 本机 Claude 安装目录 | 12 月 18 日直接运行安装版脚本，已打开窗口、快捷键唤起、固定测试词完整采集、真实长回答原会话续取通过 | 未验证 Claude 宿主自然语言触发。新版提示词仅做离线回放 |
| Windows 本机 | 12 月 16 日 Codex 安装版在同一进程内从新建、回读、一次提交、生成等待、长回答滚动到复制校验全部通过，助手随后使用本次真实材料生成对话内周报预览。另一个真实请求及两次合成测试均已验证按原标识续取 | 没有在 Claude 宿主发起另一次真实请求。实测仅覆盖本机当前企微客户端，未验证其他版本，也不能保证聊天检索完整性 |
| macOS（12 月 5 日记录） | 快捷键、侧栏、窗口放大和长回答完整采集 | 指定来源、断点恢复真机验证 |

本机快捷键 Alt+Shift+D，传 `--assistant-hotkey shift-alt-d`。Windows 默认 double-ctrl 保持不变。UIA 仅暴露静态信息时，普通入口视觉验证不授权交互。显式 `--windows-visual new|draft|collect` 分阶段执行。忽略输入框外动态推荐，不点击、不以推荐内容判断状态。框内卡片、已有草稿或遮挡须停止。

## 12 月 16 日真实周报验收

- 用户授权本轮在场真实采集和修复验证，每次新验收仅提交一次，已提交的请求仅可续取，不得自动重发。该授权仅限当前会话。报告仅在对话中预览，项目文档只记录技术验收状态。
- 周期为 2026-12-14 至 12-18，实际仅采纳截至运行日已发生的工作。前两次 `103210-KYXK`、`103426-T9BT` 在粘贴前停止。已复现光标闪烁使占位文字 OCR 框高度由 12 变 18 像素，修复后两个安装目录各 29 项文件校验一致。
- Codex 安装版 `103823-9DDT` 10:38:50 提交一次，标识尾号 1093。长回答页面的新建会话标签复核低于门槛，执行者停止等待，保留原诊断并补记中断摘要。已改为在同帧、唯一且文字一致时允许多留一圈边缘复核，置信度门槛仍为 0.75。
- `104934-RBBK` 仅续取，三次滚动只前进约 125 像素，返回 75。已改为从精确首标开始固定指针，逐步复核前台、指针位置及连续画面间的垂直位移，遇工具栏或无法确认位移时结束本段。最多三段，合计不超过 96 格，不点击正文。安装版 `105335-72FD` 仅续取，在第 39 格发现唯一工具栏，首尾标识及非空正文验证通过，退出 0，原请求已完成。
- 修复后独立验收 `105506-H8QX` 从 Codex 安装版直接运行 `python -u -B -X utf8`，参数为 `--windows-visual collect --assistant-hotkey shift-alt-d --period 2026-12-14..2026-12-18 --stable-seconds 5`。10:55:06 启动，10:55:36 回读一致，10:55:37 只提交一次（尾号 3683）。10:59:46 一段 40 格滚动后发现工具栏，10:59:54 确认唯一尾标与工具栏，约 11:00:07 返回 0。全程没有中断、用户接管或续取。剪贴板中首尾标识及非空正文再次核对通过。
- 助手仅用最后一次 stdout 返回的当周材料生成对话预览，区分个人事项、团队进度和建议，未导出报告或原始材料。采集器本身只返回素材。不能从群聊中的提醒推断本人已完成交付。未改动 `outputs/`。上述真机通过后只同步了采集说明，运行脚本没有再变更。
- 本轮使用安装版采集命令六次，两次输入前停止，两个不同真实请求各提交一次，另两次仅续取首个真实请求。另做了只读页面检查和一次空白新建的光标复现，未额外输入或提交。两个成功运行自动清理本次诊断，四份失败或中断诊断均保留 `trace.jsonl` 和 `failure_summary.md`。**无待续取请求，无需再提交。** 后续新的真实采集需重新确认用户在场、提示词及操作范围。

## 12 月 16 日合成测试与恢复边界

诊断在 `%TEMP%\wecom_runs\20261216-<下表编号>\`。共 13 次运行，2 次不同请求各提交一次，2 次续取成功，11 份中断或失败诊断均保留了 `failure_summary.md`。**两个请求均已取回，没有待恢复的会话。**

| 测试 | 首次提交 | 成功续取 | 证据 |
| --- | --- | --- | --- |
| 固定短句 | `095617-UYS6` | `095929-AZGG` | 标识尾号 9281，返回「自动采集测试成功」 |
| 虚构周报 | `100816-SKBE` | `102224-AS8D` | 尾号 0269，续取用 `--stable-seconds 5`，退出 0。正文两行逐字一致。已在对话中分开已完成和未执行的计划 |

- 已修复或增强首次置前等待、识别前后窗口校验、长中文草稿、短回答工具栏、悬停遮挡和高亮复制图标。12 月 15 日的通用窗口错误无法反推具体原因。12 月 16 日确认企微自身悬停浮层会挡住后续操作。导航文字分数不足时在同帧复核唯一候选，门槛仍为 0.75。
- 用户在本轮中途临时委托 Codex 自行处理测试。委托限本轮虚构材料，未持久化为授权。本轮委托后仅新增一次提交，未为验证不中断运行而重复提交。不得把测试内容当成工作证据。
- 下一次真实使用前展示 `--windows-visual collect --prompt-only` 生成的提示词并重新确认在场、允许的窗口操作、剪贴板覆盖和单次提交。返回 75 时保留原会话与标识，另行授权后用原周期和 `--resume-fingerprint` 续取。仅在确认允许置前唯一已打开的大圆窗口后加 `--resume-activate`。不要重发。

## 离线验证与保留项

在仓库根目录执行。预览契约沿用系统默认编码以匹配子进程。

```powershell
python -B -X utf8 performance-report-assistant/scripts/_validate_assistant_navigation.py
python -B -X utf8 performance-report-assistant/scripts/_validate_visual_collection.py
python -B performance-report-assistant/scripts/_validate_preview_first_contract.py
python -B -X utf8 performance-report-assistant/scripts/_validate_entry_navigation.py
python -B -X utf8 performance-report-assistant/scripts/_validate_perf_acceptance.py
python -B -X utf8 performance-report-assistant/scripts/_validate_copy_fix.py
python -B performance-report-assistant/scripts/_validate_result_fix.py
python -B -X utf8 tests/windows_visual_roundtrip.py
python -B -X utf8 tests/windows_visual_roundtrip.py --long-answer
python -B -X utf8 tests/windows_visual_roundtrip.py --long-answer --from-shortcut
git diff --check
```

12 月 18 日上列七组脚本分别通过 134、52、127、10、19、43、42 项，共 427 项，无失败。旧版 v7 正文 OCR 样本缺失，相关回放跳过，未计入通过数。19 个 Python 文件在内存中编译通过。另有 `tests/windows_visual_roundtrip.py`，使用真实 OCR、模拟桌面和剪贴板，包含粘贴长提示词、单次模拟提交、生成过渡、复制和仅清理本轮诊断。`--long-answer` 在首尾分屏的情况下额外验证标题渲染、原始 Markdown 复制、四次滚动、一次复制和整段正文一致。测试参数可追加本机 Skill 目录。真实图片回放另需本地样本。

12 月 18 日最终 Claude 安装版已通过短回答和滚动长回答离线回放。追加 `--long-answer --from-shortcut` 时，模拟主屏企微发出一次快捷键、两次无前台句柄后在副屏发现大圆，使用真实 OCR 完成一次模拟提交、四次滚动和一次复制，整段回答核对通过。

12 月 16 日版本的短回答回放在 Codex 安装目录通过，跨屏长回答回放在仓库和两个安装目录均通过。模拟时简写的四字占位提示在密集页面置信度为 0.74，按要求拒绝交互。改用接近实际长度的模拟占位提示后测试通过，没有降低程序门槛。

仓库及两处安装版还验证了本周日期解析、提示词预览、手动输入、预览不落盘和临时 Excel 模板副本。重新打开后目标值、合并区域、样式、行高列宽、公式及审批栏正确，原件哈希不变。没有导出用户工作报告。

四份已完成的入口、回退、多屏、输入框任务单已归并。保留 `outputs/` 中 2026-06-29 至 07-03 的周报、Git 统计及两份企微结果，保留旧版运行模板和回归脚本。未经独立授权不得清理失败诊断。
