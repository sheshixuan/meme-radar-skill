# meme-radar-skill

DSH(DeepSeek Harness)技能:监控社交媒体爆点/热搜,自动在加密货币市场检索同名 meme 币(如《牛来》同名币),汇总流动性、市值、成交、币龄、买卖压力等数据,并按固定评分规则给出**分档购买建议**与风险提示。

> ⚠️ 本技能只做信息侦察与档位建议,**不构成投资建议**。meme 币是高波动高风险资产,存在归零、撤池、貔貅(只能买不能卖)、合约漏洞等风险,请自行完成链上尽调后再决策。

## 功能

- 双模式:**用户指定话题**或**自动扫描热搜**(头条/哔哩/百度),每轮最多挑 3–5 个候选话题;
- **反常热点过滤**:每条热搜自动打反常度(0–10)= 榜单动力学(新进榜/排名飙升/热度突增,两次运行自动对比)+ 梗化语言信号 - 常规新闻黑词罚分;常规新闻(时政/校园/财经/灾害/体育)自动降权,默认只展示反常热点;
- 关键词变体:中文原名 / 拼音连写 / 拼音分词 / 英文意译 / 缩写(每个话题 ≤8 个);
- 数据源:DexScreener 公开搜索 API(无需 key,内置浏览器 UA、1s 限流、退避重试),失败自动降级 GeckoTerminal / web_search;
- 四维评分(匹配度 / 流动性 / 币龄 / 活跃度,0–11 分)+ 红旗一票否决(流动性 <$5k、24h 无买单、极新却高市值、单 pair 微型池);
- 输出:终端 markdown 主表 + 完整 JSON 存档(`reports/`),档位:关注·轻仓(≤2%)/ 观察 / 回避;
- 能识别中文与拼音检索、跨链同名币、蹭热度错别字币(如 主升狼 ≠ 主升浪)。

## 目录结构

```
meme-radar-skill/
├── SKILL.md                 # DSH 技能的 frontmatter + 操作指令(技能本体)
├── scripts/
│   └── meme_radar.py        # Python 3 标准库:hot / scan 两个子命令
├── reports/                 # 示例报告与数据存档(2026-08-17 快照)
├── README.md
└── LICENSE                  # MIT
```

## 安装(DSH)

把整个目录复制到 DSH 的用户技能根目录(命名必须为 `meme-radar`,DSH 会自动发现):

```bash
cp -R meme-radar-skill ~/.dsh/skills/meme-radar
# 验证:在 DSH 会话中调用 skill 工具,名字应为 meme-radar
```

或放到当前项目的 `.dsh/skills/meme-radar`(仅该项目会话可用)。

## 使用

在 DSH 会话中直接说:

- 「用 meme-radar 扫一下今天的热搜,看看有没有新 meme 币」;
- 「查一下 XX 有没有对应的 meme 币」——模型会自动加载本技能并按流程执行。

也可手动运行脚本:

```bash
# 1. 热搜快照(反常度评分;第二次运行起自动做新进榜/飙升对比)
python3 scripts/meme_radar.py hot --top 15                 # 默认阈值 4
python3 scripts/meme_radar.py hot --min-anomaly 6 --state ./state.json

# 2. 对某话题检索 meme 币(自动生成变体;这里演示直接给变体)
python3 scripts/meme_radar.py scan \
  --kw 牛来 niulai "niu lai" "bull comes" NIU \
  --min-liq 5000 --out ./reports

# 3. 输出 JSON(供程序消费)
python3 scripts/meme_radar.py scan --kw 牛来 niulai --json
```

## 评分规则

| 维度 | 权重 | 规则 |
|---|---|---|
| 匹配度 | 0–3 | symbol/name 精确命中关键词族 =3;部分命中 =1;无关 =0 |
| 流动性 | 0–3 | ≥$100k=3; $30k–100k=2; $10k–30k=1; <$10k=0 |
| 币龄 | 0–3 | 10分钟–24h=3; 1–3天=2; >3天=1 |
| 活跃度 | 0–2 | 24h量/市值 ≥0.3=2; 0.1–0.3=1; <0.1=0; 24h买>卖 +1(封顶) |

总分 ≥8 且无红旗 → **关注·可 ≤2% 资金轻仓试仓**;5–7 → **观察**;≤4 或有红旗 → **回避**。止损参考:跌破入场价 30% 或流动性 <$10k 立即离场。

`hot` 的反常度 = 榜单动力学(新进榜 +3 / 排名飙升 +1~2 / 热度突增 +1~2)+ 梗化语言信号(0–4,传播词/口语梗/低门槛名词/悬念句式)- 常规新闻黑词罚分(0/2/4,同时命中梗化信号时罚分减半);阈值默认 4(`--min-anomaly` 调整)。榜单对比依赖状态文件 `.meme-radar-hot-state.json`(默认当前目录,`--state` 指定,`--state none` 关闭),首次运行按语言信号初筛。

## 数据源与已知限制

- DexScreener `GET /latest/dex/search?q=<词>`,支持中文与拼音,无需 API key;
- 热搜:头条 `hot-event/hot-board`、哔哩 `search/square`、百度 `top.baidu.com/board`(HTML);微博接口返回 403,暂未接入;
- python `urllib` 裸请求会被 DexScreener 拒绝(403),脚本已内置浏览器 User-Agent;
- 依赖 Python 3 标准库(3.9+ 已验证),无需第三方包;
- 定时/后台持续监控不在技能范围内(技能在每次被调用时执行),可按需用 cron/launchd 定时调用脚本。

## 示例报告

见 `reports/demo-report-20260817.md`,内含 牛来 / 胖东来 / A股主升浪 三个话题的完整侦察样例;`reports/meme-radar-scan-*.json` 为对应原始数据存档(2026-08-17 快照)。

## License

MIT © 2026 sheshixuan
