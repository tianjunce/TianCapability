# query_pest_reports

查询已入库的稻纵卷叶螟公开报告。支持按地区、信息类别和报告发布日期查询，最多返回 20 条。未指定日期时按报告发布日期从新到旧排序。返回的 `time_text` 保留实测或预测时段的原文表达。

服务复用现有 `DB_HOST`、`DB_LOGIN_USER`、`DB_LOGIN_PASSWORD` 连接配置，目标库需要包含 `pest_*` 表。查询路径只执行 SELECT。

地区可传名称、完整省市县名称或有效六位编码。统一加载 `app/services/region_resolution/data/china_regions_2025.json`，不维护手写地名字典，也不需要把目录导入数据库。目录首次使用时加载并缓存；更新后重启服务。

当前目录为 `cn-admin-2025-12-31-v1`，共 3212 条（省级34、地级333、县级2845），港澳台只有省级条目。不包含乡镇、历史代码迁移或2026年内全部变动。来源及校验信息保存在 JSON 顶层，riceai 入库端应使用逐字节相同的文件。

全国、所有地区等明确表达取消地区过滤；未提供地区为兼容旧接口默认全国，并在 query_interpretation 标记 legacy_default。标准地区查询包含本级及目录中的下辖地区，使用真实 parent_code 关系和参数化 IN。未知地名不再静默退回原文地点匹配。

同名地区返回 `region_ambiguous`，未知名称或编码返回 `region_unrecognized`，均在连接数据库前停止。TianAI skill 显式配置 input_error_fields 后可转为参数追问；其他客户端自行处理错误码，不应把解析失败回答成当地没有虫情。

默认返回最新10条、最多20条虫情记录（非报告数），无全国聚合或分页。has_more 表示截断，不代表全国覆盖完整。日期仅过滤报告发布日期，不是实际发生/预测日期。query_interpretation 附带标准地名、编码、目录版本、date_basis=publication 及 result_scope=latest_records。

部署检查：模块与 JSON 必须一起发布；使用 wheel 时需将 data/*.json 加入 package-data 并核对产物。已有历史地区关联不会自动回填，应先只读审计再制定迁移。

请求示例

```json
{"context":{"request_id":"pest-demo"},"input":{"region_text":"江津区","information_type":"observation"}}
```

接口返回 `records`、`reference_list`、`query_interpretation` 和 `has_more`。共享虫种以及待核实的记录不参与面向用户的查询。
