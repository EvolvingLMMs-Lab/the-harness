---
github: minor
---
`github` can now watch specific repositories (`repos` channel field or `--repos owner/repo,...`) directly for new and updated issues and pull requests without GitHub Watch, adds `pulls_and_issues`, `pulls` and `issues` wake policies, and includes pull request file diffs and recent issue/PR comments in `github.read`.
<!-- zh -->
`github` 渠道现支持直接监听指定仓库（渠道 `repos` 字段或 `--repos owner/repo,...`）的新增与更新 Issue 和 Pull Request（无需开启 GitHub Watch），新增 `pulls_and_issues`、`pulls`、`issues` 唤醒策略，并在 `github.read` 中返回 PR 变更文件补丁与近期评论列表。
