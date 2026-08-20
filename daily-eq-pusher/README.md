# Daily EQ Pusher

每日情商速递 - 自动抓取微博热搜、知乎热榜、百度热榜、抖音热点、小红书热门内容，通过 DeepSeek 筛选出与沟通技巧、情感关系、幽默段子、情商提升相关的内容，推送到微信。

## 功能

- 多源聚合（微博热搜 + 知乎热榜 + 百度热榜 + 抖音热点 + 小红书热门）
- DeepSeek AI 智能筛选分类 + 详细摘要（无需点链接即可阅读）
- 可展开/收起的内容格式（`<details>` 折叠）
- 每日一笑 😂（2 个原创笑话）
- PushPlus 推送到微信（HTML 模板）
- 降级方案（AI 不可用时用规则匹配 + 备用笑话）
- 自动重试 + 指数退避
- 环境变量校验（缺 key 时清晰报错）

## 推送内容

| 栏目 | 说明 |
|------|------|
| 💬 沟通技巧 | 对话技巧、聊天艺术、如何回应、赞美与道歉 |
| ❤️ 情感关系 | 恋爱心理、约会技巧、关系建议 |
| 😄 幽默段子 | 搞笑段子、神回复、文字梗 |
| 🧠 情商提升 | 情绪管理、同理心、社交意识、职场关系 |
| 🎉 社交火花 | 聚会话题、破冰技巧、朋友圈文案 |
| 😂 每日一笑 | 每天 2 个原创笑话 |

## 部署

1. Fork 本仓库
2. 在 Settings → Secrets and variables → Actions 中添加：
   - `PUSHPLUS_TOKEN`：PushPlus 推送 token
   - `DEEPSEEK_API_KEY`：DeepSeek API key
3. （可选）`WEIBO_COOKIE`：微博登录 Cookie，聚合 API 不可用时的降级方案
4. （可选）`ZHIHU_COOKIE`：知乎登录 Cookie（含 `z_c0`），用于知乎热榜抓取
5. GitHub Actions 每天北京时间 ~7:00 自动运行，也支持手动触发

## 本地运行

```bash
pip install -r requirements.txt
set PUSHPLUS_TOKEN=your_token
set DEEPSEEK_API_KEY=your_key
python eq_pusher.py
```

## 数据源说明

| 平台 | 方式 | 状态 |
|------|------|------|
| 微博热搜 | 聚合 API (`api.guiguiya.com`) | ✅ |
| 百度热榜 | 聚合 API + 直接爬取降级 | ✅ |
| 抖音热点 | 直接 API | ✅ |
| 知乎热榜 | 需提供 `ZHIHU_COOKIE` 环境变量 | ⚠️ |
| 小红书热门 | 官方 API 需设备签名，暂不可用 | ❌ |

> **知乎热榜修复方法**：在浏览器登录知乎 → F12 → Application → Cookies → 复制完整 Cookie 字符串 → 设为 `ZHIHU_COOKIE` 环境变量。其中关键字段是 `z_c0`。
