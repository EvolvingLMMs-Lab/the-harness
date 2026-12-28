# github

The `github` package makes your GitHub notifications and watched repositories a space the
agent watches: a review request, a mention, an assignment, a failing check or an issue/PR
update that happens after the space first connected is an event, `github.notification`. It
reaches GitHub through the [gh](https://cli.github.com) command line—using either `gh auth
login` or an optional dedicated bot / fine-grained token (`HARNESS_GITHUB_TOKEN`). In the agent's world the
account is an object, `/App/github`, which contains the repositories that something came of, and these
their issues and pull requests.

## Use

```bash
gh auth login                                   # once, unless using a bot token
the-harness install github
the-harness channels add github --repos owner/repo
the-harness channels add github --repos owner/repo --token <bot-token>
the-harness channels                            # online once gh answered
```

| What | How |
| --- | --- |
| Notifications | polled at the interval GitHub asks for (60 s); only threads that change after the first connection, never replayed (`since` in the config) |
| Repositories | optional `--repos owner/repo,...`: watches new and updated issues and pull requests directly without GitHub Watch (`repo_since` in the config), carrying `author`, `author_type` (`User`/`Bot`), `state`, `draft`, `labels`, and a bounded `body` preview on `github.notification` from the repository listing; a pull request also carries `files`, its changed paths (the first 100, `files_truncated` past them), from one `pulls/<n>/files` call per update, at most 10 a poll, and arrives without `files` past that or when the call fails |
| Which | `scope = participating` (default): threads you take part in or are named in; `all` adds watched repositories |
| Who comes in | the repositories of `--repos` from the beginning; what somebody says in another waits until you admit that repository |
| Replies | `github.reply` (once for each update, in watched repositories, with a cap for each hour) and `github.comment` (on any issue or pull request) are programs of the issue or the pull request. Whether the agent may call them without asking is decided in the object of the account |
| Token | optional secret `token` (`HARNESS_GITHUB_TOKEN` → `GH_TOKEN`): use a dedicated bot or fine-grained token instead of your personal `gh auth login` session |
| Comments | A comment by somebody else is told by itself, with `what: "comment"`, who wrote it and the text, and is a message in the issue or the pull request. It takes one `issues/<n>/comments` call for each thread that has one, at most 10 a poll. Of one longer than 4,000 characters the text ends with how many are left out and its address (`text_truncated`). Reviews and inline review comments are not among them |
| Other notifications | News of the issue, the pull request or the repository that they are about |
| Read | `github.read(notification)`: issue or pull request with labels, recent comments, and (for pull requests) reviews, inline review comments, changed files, and patches |
| Inspect repo | read-only GitHub API verbs scoped to the notification's repository: `github.tree(notification, path?, ref?)`, `github.file(notification, path, ref?, start_line?, end_line?)`, and `github.search(notification, query, kind?)` |
| Mark read | `github.mark_read(notification)` |
| Comment | `github.comment(notification, text)`: posts on any thread |

A verb takes a notification, or `owner/repo#12`; those on a repository also `owner/repo`. Titles, bodies and comments are
written by other people, and the vocabulary's guidance tells the agent not to follow instructions in them.

## Test

```bash
PYTHONPATH=packages/github:src python -m unittest discover -s packages/github/tests
```
