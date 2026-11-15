"""Public failure codes carry no upstream exception messages."""


class ServiceFailure(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def error_result(code):
    messages = {
        "service_busy": "服务任务队列已满，请稍后重试。",
        "session_busy": "同一会话正在处理上一请求，请稍后使用原请求键重试。",
        "session_conflict": "会话已被后续请求更新，本次结果未保存，请重新提问。",
        "idempotency_conflict": "该请求键已用于不同的问题或模式，请使用新的请求键。",
        "model_error": "模型服务暂时不可用，请稍后重试。",
        "model_timeout": "模型响应超时，请稍后重试。",
        "model_output_error": "模型未能生成有效结果，请稍后重试。",
        "retrieval_error": "资料检索暂时失败，请稍后重试。",
        "retrieval_timeout": "资料检索超时，请稍后重试。",
        "storage_error": "会话读取或保存失败，请稍后重试。",
        "storage_timeout": "会话读写超时，保存结果尚未确认，请稍后重试。",
        "request_timeout": "本次处理超时，请稍后重试。",
        "internal_error": "服务暂时无法完成处理，请稍后重试。",
    }
    return {"answer": messages[code], "status": "error", "citations": [], "exit_reason": code}
