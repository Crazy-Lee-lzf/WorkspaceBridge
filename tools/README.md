# Tools

将 OpenAI Tunnel Client 放置为：

```text
tools\tunnel-client.exe
```

也可以把 `tunnel-client.exe` 所在目录加入系统 `PATH`。管理脚本会优先使用项目内文件，找不到时再从 `PATH` 查找。

Tunnel Client 二进制文件被 Git 忽略，不应提交到仓库或包含在源码 Release 中。
