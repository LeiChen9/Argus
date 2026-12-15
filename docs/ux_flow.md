# Argus — 体验动线与引导（约定）

Last updated: 2026-12-09

工具类产品，不背生命周期闭环；它要在**一次求职周期内**告诉用户"现在在哪、下一步最值得做什么"，并把要去的对方递到手上。本文只记约定，不记实现细节。

## 一条原则

**Chat = 指挥台，tabs = 工作台，靠「阶段 + 交接」连。**

- Chat 负责判断与收口：每轮给**一个**下一步，需要跳转时吐 `action` 卡。
- tabs（Jobs / Career / Resume / Me）负责放产物、让人改；每屏的空态/末尾也要递下一步。
- 两头共享同一个 `stage()`（后端派生，纯函数），保证"我在哪"只有一个事实源。

## 阶段表（派生，不落盘）

`stage()` 从 persona / resumes / applications 派生。**建议，不是关卡**：用户随时可跳到任意 tab，这里只回答"现在最值得做的一件"。

| key | 检测 | 主动作 | 落到 |
|---|---|---|---|
| `no_resume` | persona 无 work_history | 上传简历 | chat |
| `no_target` | 有履历、target 空 | 选方向 | jobs |
| `not_mined` | 有方向、无简历有 edits | 开始挖经历 | chat |
| `not_reviewed` | 挖过（edits>0）、无 review.verdict | 筛一筛简历 | chat |
| `no_application` | 有 review、applications 空 | 贴 JD 试试 | chat |
| `applying` | applications 非空 | 准备面试 | chat |

## `action` 卡契约

chat 响应在现有 `jobs` / `suggestions` / `resume` 之外，加一列：

```json
{ "actions": [ { "label": "去选方向", "view": "jobs" } ] }
```

**由 `stage()` 的 `cta` 派生（非模型产出），只带"离开 chat 去别处"的下一步**——chat 内部的"挖/筛/贴 JD"靠文字引导，不放空按钮。前端渲染成按钮，点击走 `nav.navigate(view)`（带对应 loader）。它是指挥台通到工作台的交接件。

## 两个已定取舍

1. **不导出文件，产物以「可复制的文本」离开**（整份复制、单段复制）。格式是用户自己文档的事，我们只保证文本。
2. **Career 降级为可选**，不再是挖经历的门槛；挖按"一个方向的能力"走，Career 地图是"想看清一类岗位全貌"时才生成。

## 切片顺序（每片独立可上线）

1. 后端 `stage()` + `/api/me` 带出（本片，先不改 UI）
2. 首页「求职主线」只读块 + 一个主动作
3. chat 加 `actions` 卡 + system prompt 注入 stage（拱心石）
4. 上传后即时诊断卡
5. 挖掘进度（复用 `resume.edits` + `critique.needs_mining`）
6. 解耦挖与 Career ✓ —— 按方向即时抽能力：选完方向即可 `start_resume` 开挖，能力快照存进简历、`critique` 读它，不再等 Career 聚类；地图改为可选。
7. 复制全文 / 复制该段
