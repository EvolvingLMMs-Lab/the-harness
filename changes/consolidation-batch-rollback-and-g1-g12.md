---
agent: minor
---
Maintenance consolidation writes now record tamper-evident `ConsolidationBatch` journals with owner-gated dual-mode rollback (exact full-batch undo and conflict-safe partial inverse patches that preserve subsequent owner edits), backed by the permanent G1–G12 unified consolidation acceptance suite.
<!-- zh -->
后台整理写入现已记录防篡改的 `ConsolidationBatch` 批次账本，支持由主人授权的双模式原子回滚（无后续修改时的全量逐字段还原，以及存在后续修改时的冲突保护型局部逆向补丁），并配套永久化的 G1–G12 对抗验收测试套件。
