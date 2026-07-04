---
name: web-search
description: 在浏览器中搜索关键词并提取页面内容
license: MIT
compatibility: agent-os-win, agent-os-linux
allowed-tools: browser_navigate, browser_extract
version: 1.0.0
author: agent-os
---

# 网页搜索技能

## 触发条件
用户提到"搜索"、"查询"、"查一下"、"百度"等关键词时匹配此技能。

## 执行步骤
1. 使用 browser worker 的 search 动作
2. 传入 params: {"query": "搜索关键词", "engine": "google"}
3. 等待页面加载完成
4. 使用 extract_text 动作提取页面内容
5. 将提取的内容返回给用户

## 搜索引擎
- Google (默认): https://www.google.com/search?q=
- Bing: https://www.bing.com/search?q=
- 百度: https://www.baidu.com/s?wd=

## 注意事项
- 搜索结果页面可能需要滚动才能看到全部内容
- 提取的文本应该截断到合理长度（约2000字符）
- 如果页面加载超时，返回错误信息
