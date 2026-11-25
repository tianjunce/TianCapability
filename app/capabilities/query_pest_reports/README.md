# query_pest_reports

查询已入库的稻纵卷叶螟公开报告。支持按地区、信息类别和报告发布日期查询，最多返回 20 条。未指定日期时按报告发布日期从新到旧排序。返回的 `time_text` 保留实测或预测时段的原文表达。

服务复用现有 `DB_HOST`、`DB_LOGIN_USER`、`DB_LOGIN_PASSWORD` 连接配置，目标库需要包含 `pest_*` 表。查询路径只执行 SELECT。

地区可传六位行政区划代码。重庆、常山、富阳、黄埔、尤溪、鄂州等已配置地区支持简称和行政区全称，使用地区编码匹配。其他名称按报告记录中的原文地点匹配。省级和地市级编码可匹配下辖地区。命中某地区的记录仍保留原文覆盖范围，例如局部田块。

请求示例

```json
{"context":{"request_id":"pest-demo"},"input":{"region_text":"江津区","information_type":"observation"}}
```

接口返回 `records`、`reference_list`、`query_interpretation` 和 `has_more`。共享虫种以及待核实的记录不参与面向用户的查询。
