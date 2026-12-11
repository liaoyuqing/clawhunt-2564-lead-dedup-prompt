"""lead_dedup 提示词 v1 工具箱（离线、确定性、零外发）。

模块划分：
- constants      固定常量（模型参数、字段白名单、枚举、动作表）
- privacy        联系人信息识别（请求前与输出后各扫一次）
- request_builder 请求构造 + 字段白名单投影 + needs_ai 过滤
- postcheck      JSON Schema 校验 + 信用代码冲突降级 + 删除护栏
- mock_model     离线模拟模型端点（进程内 + 可选回环 HTTP 服务）
- evaluate       30 对回归评测与运行记录
"""

__version__ = "1.0.0"
