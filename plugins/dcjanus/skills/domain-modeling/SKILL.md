---
name: domain-modeling
description: 为项目厘清有歧义的领域术语与边界，或编写、修订 GLOSSARY.md 和架构决策记录（ADR）。
---

# 领域建模

在设计过程中主动构建并校准项目的领域模型：质疑术语、构造边界场景。只讨论方案时，在回复中记录已确认的定义和仍有分歧的术语。仅仅读取 `GLOSSARY.md` 以沿用词汇不属于此 skill；只有需要改变模型时才使用它。

## 文件结构

大多数仓库只有一个领域驱动设计（DDD）中的[限界上下文](https://martinfowler.com/bliki/BoundedContext.html)：

```text
/
├── GLOSSARY.md
├── docs/
│   └── adr/
│       ├── 0001-event-sourced-orders.md
│       └── 0002-postgres-for-write-model.md
└── src/
```

如果根目录存在 `GLOSSARY-MAP.md`，说明仓库包含多个上下文。该文件应指向每个上下文的位置：

```text
/
├── GLOSSARY-MAP.md
├── docs/
│   └── adr/                          ← 系统级决策
├── src/
│   ├── ordering/
│   │   ├── GLOSSARY.md
│   │   └── docs/adr/                 ← 上下文级决策
│   └── billing/
│       ├── GLOSSARY.md
│       └── docs/adr/
```

按需创建文件：确认第一个术语时才创建 `GLOSSARY.md`，需要记录第一条 ADR 时才创建 `docs/adr/`。

## 会话期间

### 对照词汇表检查

用户使用的术语与 `GLOSSARY.md` 冲突时，立即指出。例如：“词汇表将‘取消’定义为 X，但你现在似乎是指 Y——以哪个为准？”

### 收紧模糊语言

用户使用含糊或含义过载的词时，提出精确的规范术语。例如：“这里的‘账号’是指 Customer 还是 User？它们是两个不同概念。”

### 讨论具体场景

讨论领域关系时，用具体场景进行压力测试。主动构造边界案例，迫使概念之间的边界变得精确。

### 与代码交叉验证

用户描述系统行为时，检查代码是否一致。发现矛盾便直接指出，例如：“代码会取消整个 Order，但你刚才说可以部分取消——以哪个为准？”

### 即时更新 GLOSSARY.md

任务包含文档修改时，术语一经确认就更新 `GLOSSARY.md`，不要集中到最后处理。格式遵循 [GLOSSARY-FORMAT.md](GLOSSARY-FORMAT.md)。

`GLOSSARY.md` 只能包含词汇定义，不能包含实现细节；不要把它当作规格、草稿或实现决策仓库。

### 谨慎提出 ADR

只有同时满足以下三个条件时，才建议创建 ADR：

1. **难以逆转**：日后改变决定的成本显著。
2. **缺少背景便难以理解**：未来读者会疑惑为什么这样设计。
3. **源于真实取舍**：确实比较过替代方案，并基于明确理由做出选择。

缺少任一条件就跳过 ADR。格式遵循 [ADR-FORMAT.md](ADR-FORMAT.md)。
