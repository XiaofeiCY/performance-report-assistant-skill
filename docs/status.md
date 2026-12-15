# 当前交接快照 · 2026-12-15

本页只保留当前事实、风险和下一步。后续更新替换对应段落。入口为根目录 `AGENTS.md`，历史实现见本地 Git。切换窗口先运行 `git status --short --branch` 和 `git log -4 --oneline`。

## 当前工作

- 仓库 `E:\work\performance-report-assistant-skill`，分支 `main`。本轮企微维护由用户指定 Codex 直接执行、用户验收。没有待派发的 Claude 任务。此轮收尾只整理、验证和本地提交，不继续开发或操作桌面。
- 本地 `79ad54c` 修复大圆入口、多屏及脱敏诊断，`8e72300` 加入 Windows 视觉交互。尚未推送。本机 `~/.claude/skills/performance-report-assistant` 和 `~/.codex/skills/performance-report-assistant` 均缺少 `scripts/wecom_visual_collection.py`，CLI 也与仓库不同。未同步，验收以仓库为准。
- 采集规则见 [企微采集说明](../performance-report-assistant/references/wecom-smart-summary-collector.md)。报告访谈和预览见 [SKILL.md](../performance-report-assistant/SKILL.md)。旧报告、测试回答和诊断不进入新周期证据。

## 已核实的真机范围

| 环境 | 通过的步骤 | 尚未通过或未测 |
| --- | --- | --- |
| Windows 本机 | 已有窗口 135943-PVL4，副屏快捷键 140653-EFNE，新建 142719-CWPN，草稿粘贴及精确回读 144400-FQVF（均为 20261215，草稿未发送） | 提交、生成、复制、首尾标识校验全链路 |
| macOS（12 月 5 日记录） | 快捷键、侧栏、窗口放大和长回答完整采集 | 指定来源、断点恢复真机验证 |

本机快捷键 Alt+Shift+D，传 `--assistant-hotkey shift-alt-d`。Windows 默认 double-ctrl 保持不变。UIA 仅暴露静态信息时，普通入口视觉验证不授权交互。显式 `--windows-visual new|draft|collect` 分阶段执行。忽略输入框外动态推荐，不点击、不以推荐内容判断状态。框内卡片、已有草稿或遮挡须停止。发送箭头和复制图标只有离线证据。

## 最近阻塞及恢复顺序

1. 第十一次测试 `20261215-144743-W8A4` 退出 1。覆盖剪贴板为 test 后预检通过，定位窗口时提示「企微目标窗口失去前台或位置发生变化」。未新建、未粘贴、**提交 0 次**，没有待恢复的回答。参数为 collect、shift-alt-d、固定测试提示文件、等待 90 秒、总预算 150 秒、保留诊断。
2. 先只读检查 `%LOCALAPPDATA%\Temp\wecom_runs\20261215-144743-W8A4\` 的 `trace.jsonl` 和 `failure_summary.md`。检查 `scripts/` 下的 `collect_wecom_smart_summary.py`、`wecom_assistant.py`、`wecom_assistant_desktop.py` 和 `wecom_visual_collection.py`。沿 AssistantRun.open/fresh、Desktop.require_foreground 和 WindowsDesktop.visual_assistant_page 核对。
3. 现有证据无法区分失焦、句柄切换和窗口边界变化。建议下一步补充脱敏分类诊断，保持原有前台、身份、遮挡和唯一性检查。不得盲重试。
4. 旧授权不沿用。真机前由用户处理旧草稿并确认在场、窗口稳定，重新明确授权覆盖剪贴板和仅向大圆提交一次测试。测试正文建议为「请保留上述首尾两行标识，中间正文仅回复『自动采集测试成功』。无需检索聊天记录，不要引用任何工作内容。」使用新标识。验收需确认仅提交一次、复制结果首行 PRAS 和末行 END-PRAS 精确对应且正文正确。返回 75 时保留原会话与标识，另行授权恢复，不重发。正式采集和安装同步另行安排。

## 离线验证与保留项

在仓库根目录执行。预览契约沿用系统默认编码以匹配子进程。

```powershell
python -B -X utf8 performance-report-assistant/scripts/_validate_assistant_navigation.py
python -B -X utf8 performance-report-assistant/scripts/_validate_visual_collection.py
python -B performance-report-assistant/scripts/_validate_preview_first_contract.py
python -B -X utf8 performance-report-assistant/scripts/_validate_entry_navigation.py
git diff --check
```

本轮导航 119 项、视觉交互 25 项、预览契约 127 项、旧版入口 10 项及两组离线截图回放均通过。真实截图离线回放另需用户本地样本，入口用 `_validate_attachment_visual.py`，空白及已答页面用 `_validate_visual_samples.py`。模拟点击不能证明真机提交成功。

四份已完成的入口、回退、多屏、输入框任务单已归并。保留 `outputs/` 中 2026-06-29 至 07-03 的周报、Git 统计及两份企微结果，保留旧版运行模板和回归脚本。未经独立授权不得清理失败诊断。
