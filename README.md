# Daily EQ Pusher

每日情商速递 - 自动抓取微博热搜、知乎热榜、百度热榜、抖音热点、小红书热门内容，通过 DeepSeek 筛选出与沟通技巧、情感关系、幽默段子、情商提升相关的内容，推送到微信。

## 功能

- 多源聚合（微博热搜 + 知乎热榜 + 百度热榜 + 抖音热点 + 小红书热门）
- DeepSeek AI 智能筛选分类
- PushPlus 推送到微信
- 降级方案（AI 不可用时用规则匹配）
- 自动重试 + 指数退避
- 环境变量校验（缺 key 时清晰报错）

## 部署

1. Fork 本仓库
2. 在 Settings → Secrets 中添加：
   - `PUSHPLUS_TOKEN`：PushPlus 推送 token
   - `DEEPSEEK_API_KEY`：DeepSeek API key
3. GitHub Actions 每天北京时间 7:00 自动运行，也支持手动触发

## 本地运行

```bash
pip install -r requirements.txt
set PUSHPLUS_TOKEN=your_token
set DEEPSEEK_API_KEY=your_key
python eq_pusher.py
```
