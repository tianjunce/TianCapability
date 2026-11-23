# web_search

DeepSeek 独立 Search/Fetch API 的批量执行封装，不调用聊天模型。

配置：在 TianCapability 的环境变量或 `.env.local` 设置 `DEEPSEEK_API_KEY`。
`DEEPSEEK_SEARCH_BASE_URL` 可选，默认 `https://api.deepseek.com`，值为官方工具 API 根地址，不包含 `/v1`。
search 和 fetch 均使用这个地址，不读取聊天模型的 `DEEPSEEK_BASE_URL`。
聊天模型切到自部署服务时，搜索工具仍走官方接口；`DEEPSEEK_API_KEY` 需填写官方 API Key。

```json
{"input":{"action":"search","items":[{"query":"DeepSeek 官方文档","count":3}]},"context":{"request_id":"web-search-demo"}}
```

POST `/capabilities/web_search`。读取网页时 input 改为：

```json
{"action":"fetch","items":[{"url":"https://api-docs.deepseek.com/zh-cn/guides/search/"}]}
```

每项通过一个独立 HTTP 请求执行，使用线程执行同步 requests，并行收集，按输入顺序返回。
单次上游请求 timeout=60 秒，capability 和 TianAI skill timeout=90 秒。
无自动重试，无自动追加 fetch，无其他搜索供应商回退。
参数原样传给上游，由上游逐项校验；一项参数错误不会丢掉其他项结果。

返回 data 包含 action、batch、item_count、success_count、failure_count、summary、results、control_results。
results 每项包含 index/input/status，成功时 data 为完整上游 JSON；失败时 error 包含 code/message，HTTP 错误另含 http_status/upstream_body。
空 results 是搜索成功但无匹配结果。全部条目失败时仍返回批次数据，不能将外层 success 当作检索成功。
control_results 提供上层规划所需标题、链接、摘要和错误；完整正文保留在 results 中，交给 Ingress。

对应 TianAI skill：`backend/app/skills/web_search/`。既有权限管理下，用户需获授权才能看到新技能。
既有 Ingress/Task/Subagent 分流和控制流程均不变。

官方文档：https://api-docs.deepseek.com/zh-cn/guides/search/
