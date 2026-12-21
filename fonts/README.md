# 编辑器字体

Git 仓库只提供[字体清单](bundled.txt)。如需制作带字体的部署包，请把已获授权的字体按清单文件名放到本目录，打包脚本只收录实际存在的清单内字体。`editor` 从 `fonts/` 只读加载，不依赖目标机器的系统字体。请仅在具备相应字体授权的环境部署，勿公开分发。

| 场景 | 建议核对 |
|---|---|
| 中文文档 | 宋体、新宋体、黑体、仿宋、楷体、等线、微软雅黑及其细体 |
| 繁体文稿 | 微软正黑体、细明体 |
| 表格、幻灯片 | Aptos、Aptos Narrow、Calibri、Arial、Arial Narrow |
| 特殊符号 | Symbol、Segoe UI Symbol、Wingdings 1–3 |

部署包不包含苹果苹方。指定苹方的文稿会使用替代字体，换行和分页可能变化。

部署包可选带有预生成字体索引，缺失时由编辑器生成。版本或字体内容变化时会自动重新生成。ONLYOFFICE 10.0 仅单独列出 Aptos 和 Aptos Narrow，Light、SemiBold、ExtraBold、Black 等附加字重即使随包提供也不会单列。

部署时需要额外字体可放到 `fonts/local/`，这个目录不会被打包。后续新增或替换字体时，先保存并关闭所有编辑页，再在项目根目录运行以下命令。

```sh
docker compose up -d --force-recreate --wait editor
```

重新打开文稿核对换行、表格列宽、图表标签及符号。仅在宿主系统安装字体不会自动同步到容器。
