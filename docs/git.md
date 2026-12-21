# 从本地项目到 GitHub

[返回 NexusOffice](../README.md)

当前项目已绑定 `git@github.com:ajian-code/NexusOffice.git`，本地 `main` 跟踪 `origin/main`。在这台电脑上直接使用第一节。以下命令以 Bash 或 Zsh 为例。

## 1. 日常修改和提交

**开始工作前**，进入项目根目录，确认分支、工作区和远程地址。

```sh
git status -sb
git remote -v
git branch -vv
```

如果当前分支是 `main` 且工作区干净，运行 `git pull --ff-only` 同步远端。已有本地修改时先检查并保存自己的工作。若提示分支分叉，按文末方法查看差异。

**改完后**，先运行 [README 中的测试](../README.md#本地开发与测试)。下面以修改 README 为例，请替换为实际改动的路径。

```sh
git status --short
git diff
git add -- README.md
git diff --cached --stat
git diff --cached --check
git diff --cached
```

`git diff` 只展示已跟踪文件中尚未暂存的改动。新文件显示在 `git status` 的 `??` 行，暂存后用 `git diff --cached` 查看内容。发现不应提交的文件时，用 `git restore --staged -- 文件名` 撤销暂存，本地文件会保留。

**确认暂存内容后**，写明改动目的并推送。

```sh
git commit -m "docs: 补充部署说明"
git push
git fetch origin
git status -sb
git rev-parse HEAD origin/main
```

最后两行提交号一致，且状态只显示 `## main...origin/main`，表示本地已与远端同步、工作区干净。只在本机提交用 `git commit`，发布到远端用 `git push`。

## 2. 换电脑或接手已有仓库

在准备存放项目的父目录执行一次克隆。Git 会自动创建目录、绑定 `origin` 并跟踪默认分支。

```sh
git clone git@github.com:ajian-code/NexusOffice.git
cd NexusOffice
git remote -v
git status -sb
```

新部署按 README 运行启动器。迁移原服务还需单独恢复配置和数据。Git 不包含本机的密码、数据卷或字体。

## 3. 首次发布另一个本地项目

在 GitHub 创建仓库后复制 SSH 地址。以下用 `OWNER/REPO` 作占位符，请换成自己的账号和仓库名。示例默认分支为 `main`，其他分支名请对应替换。

```sh
REMOTE=git@github.com:OWNER/REPO.git
git ls-remote --symref "$REMOTE" HEAD 'refs/heads/*' 'refs/tags/*'
```

只有命令成功且没有输出时才按空仓库处理。出现权限或网络错误时先解决连接问题。

### 情况 A · 远端为空

在本地项目根目录运行 `git status`。仅当提示当前目录不属于 Git 仓库时执行 `git init -b main`。已有仓库先检查当前分支和提交历史。

```sh
git remote -v
git remote add origin "$REMOTE"
git status --short
```

仅当 `origin` 尚未绑定时执行上面的 `remote add`。先写好 `.gitignore`，排除凭证、依赖、构建产物、备份和私人数据。下面以包含 README 和 src 目录的项目为例。

```sh
git add -- .gitignore README.md src/
git diff --cached --stat
git diff --cached --check
git diff --cached
git commit -m "feat: 提交首版核心代码"
git push -u origin main
```

首次推送的 `-u` 建立跟踪关系，之后可直接使用 `git push`。

### 情况 B · 远端已有 README、LICENSE 或代码

本地项目还没有提交历史时，最简单的做法是在原目录旁克隆一份，复制需要的源码，在新目录合并同名文件。这样可以保留远端历史和原始目录。

```sh
git clone "$REMOTE" project-publish
cd project-publish
git log -3 --oneline
git status -sb
```

将源码和忽略规则复制进来，保留已有许可证，逐项合并 README 和配置。跳过旧目录的 `.git`、`.env`、依赖和缓存。按第一节检查、提交并推送，确认后使用这个克隆目录继续开发。

如果本地和远端都已有需要保留的提交，先绑定远端并执行 `git fetch origin`，用 `git log --oneline --graph --all` 核对双方历史。先备份分支，再根据是否有共同祖先决定合并方式，避免强制推送覆盖他人提交。

## 4. 常见情况

| 现象 | 处理方式 |
| --- | --- |
| `origin already exists` | 运行 `git remote get-url origin`。地址正确可跳过绑定，确认需要更换时用 `git remote set-url origin "$REMOTE"`。 |
| 文件没有出现在状态里 | 用 `git check-ignore -v -- 文件名` 查看命中的规则。已被跟踪的文件可用 `git ls-files -- 文件名` 核对。 |
| 提交后才发现敏感文件 | 暂停推送，先从待发布历史清除。凭证已外泄时立即轮换。仅在 `.gitignore` 添加路径无法清除历史。 |
| 推送被拒绝或分支分叉 | 运行 `git fetch origin` 和 `git log --oneline --left-right HEAD...origin/main`。双方有共同历史且工作区干净时，可用 `git merge origin/main` 合并并复测。需要放弃正在进行的合并时用 `git merge --abort`。 |
