# 项目开发指南

[设计流程](../SETP.md) · [分层与代码规范](后端技术路线与开发规范.md) · [测试规范](测试规范.md) · [部署手册](../容器化部署与本地运行/README.md)

| 业务 | 代码入口 | 规则与决策 |
|---|---|---|
| 睡眠打卡与年度报告 | rest_records、rest_sessions、sleep_dashboard、annual_summary | [自动纠偏](../睡眠打卡自动纠偏/README.md)、[起床日归属](../adr/0004-sleep-attribution-by-wake-date.md) |
| 标准采集与运动 | notion_ingest、sport_records、notion_delivery | [投递队列](../adr/0001-notion-ingest-outbox.md) |
| 设备 | zube、zube_board | [内容接口](../zube内容下发接口/README.md) |
| 看板 | frontend/src/pages、useDashboard、components | [需求](../睡眠运动数据看板/README.md) |

入口约束见 [AGENTS.md](../../AGENTS.md)。旧专题记录当时的决定，发生变化时优先核对当前代码、测试和最新设计交付记录。
