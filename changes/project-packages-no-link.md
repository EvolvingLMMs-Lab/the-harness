---
core: patch
---
`the-harness install --project FOLDER --link` stops and changes nothing, since a project's `harness.lock` names copies only. It reported a link before and left the project with a package that did not load. Install the folder without `--link`, or link it as your own package without `--project`.
<!-- zh -->
`the-harness install --project FOLDER --link` 现在会停下，不做任何改动，因为项目的 `harness.lock` 只记录副本。此前它显示已链接，项目里却留下一个无法加载的包。请去掉 `--link` 安装这个文件夹，或者去掉 `--project`，把它链接为你自己的包。
