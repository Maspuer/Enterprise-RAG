import os
import json
import hashlib
from uuid import uuid4
import requests
import streamlit as st
from response_validation import chat_response, upload_response, evaluation_response

API_URL = os.environ.get("API_URL", "http://localhost:8000")
st.set_page_config(page_title="企业智能客服", page_icon="💬", layout="centered")
st.title("企业智能客服")
st.caption("基于企业知识库的智能售后问答")

if "messages" not in st.session_state:
    st.session_state.messages = []
if "session_id" not in st.session_state:
    st.session_state.session_id = uuid4().hex


def show_result(data):
    try:
        data = chat_response(data)
    except ValueError:
        st.error("回答数据格式异常，请重新提问。")
        return
    st.markdown(data["answer"])
    if data.get("status") == "needs_clarification":
        st.caption("请补充以上信息，我会继续处理这个问题。")
    citations = data.get("citations", [])
    if citations:
        with st.expander("查看回答依据"):
            for item in citations:
                location = f"第 {item['page']} 页" if item.get("page") else item.get("section", "")
                st.write(f"[{item['number']}] {item['source']} · {location or ''}")
                st.text(item.get("excerpt", ""))
    elif data.get("sources"):
        st.caption("参考来源：" + "、".join(data["sources"]))
    if data.get("steps"):
        labels = {"understand": "理解问题", "search": "检索资料", "context": "补充上下文",
                  "assess": "检查资料", "generate": "整理回答", "validate": "核对依据", "finalize": "完成"}
        with st.expander("处理概况"):
            st.write(" → ".join(labels.get(s, s) for s in data["steps"]))
            usage = data.get("usage", {})
            st.caption(f"检索 {usage.get('retrieval_rounds', 0)} 轮 · 耗时 {usage.get('elapsed_sec', 0)} 秒")


with st.sidebar:
    api_token = st.text_input("访问令牌", type="password", key="api_token")
    identity = hashlib.sha256(api_token.encode()).hexdigest()
    if st.session_state.get("identity") != identity:
        st.session_state.messages = []
        st.session_state.session_id = uuid4().hex
        st.session_state.pop("pending_request", None)
        st.session_state.identity = identity
    auth_headers = {"Authorization": "Bearer " + api_token} if api_token else {}
    if st.button("新建会话"):
        st.session_state.messages = []
        st.session_state.pop("pending_request", None)
        st.session_state.session_id = uuid4().hex
        st.rerun()
    st.header("知识库管理")
    uploaded = st.file_uploader("上传文档", type=["pdf", "docx"])
    with st.expander("文档适用范围（可选）"):
        document_metadata = {key: st.text_input(label) for key, label in (
            ("product", "产品"), ("model", "型号"), ("version", "版本"), ("effective_date", "生效日期 YYYY-MM-DD"))}
    if uploaded and st.button("上传并索引"):
        with st.spinner("正在上传并建立索引..."):
            try:
                response = requests.post(f"{API_URL}/api/upload/",
                    files={"file": (uploaded.name, uploaded.getvalue())},
                    data={"metadata_json": json.dumps({k:v for k,v in document_metadata.items() if v.strip()})},
                    headers=auth_headers, timeout=300)
                response.raise_for_status()
                st.success(upload_response(response.json()))
            except (requests.RequestException, ValueError, KeyError):
                st.error("上传失败，请检查文档、后端日志或稍后重试。")
    st.divider()
    st.header("RAG 评估")
    st.caption("评估会调用模型并产生 API 费用。")
    if st.button("运行评估"):
        with st.spinner("正在评估..."):
            try:
                response = requests.post(f"{API_URL}/api/eval/", headers=auth_headers, timeout=1800)
                response.raise_for_status()
                summary = evaluation_response(response.json())
                for key, label in [("avg_hit_rate", "检索命中率"), ("avg_mrr", "MRR"),
                                   ("avg_faithfulness", "忠实度"), ("avg_answer_relevance", "答案相关性")]:
                    value = summary.get(key)
                    st.metric(label, f"{value:.0%}" if value is not None else "未评分")
            except (requests.RequestException, ValueError, KeyError):
                st.error("评估失败或等待超时，请查看后端报告和日志。")

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        if message["role"] == "assistant":
            show_result(message["result"])
        else:
            st.markdown(message["content"])

if query := st.chat_input("请输入您的问题"):
    previous_request = st.session_state.get("pending_request")
    if not previous_request or previous_request["query"] != query:
        st.session_state.pending_request = {"query": query, "request_id": uuid4().hex}
    st.session_state.messages.append({"role": "user", "content": query})
    with st.chat_message("user"):
        st.markdown(query)
    with st.chat_message("assistant"):
        with st.spinner("正在查找资料并处理问题..."):
            try:
                response = requests.post(f"{API_URL}/api/chat/", json={"query": query,
                    "session_id": st.session_state.session_id,
                    "request_id": st.session_state.pending_request["request_id"]}, headers=auth_headers, timeout=120)
                response.raise_for_status()
                data = chat_response(response.json())
                st.session_state.session_id = data.get("session_id", st.session_state.session_id)
                if data.get("status") != "error":
                    st.session_state.pop("pending_request", None)
            except (requests.RequestException, ValueError):
                data = {"answer": "请求失败或超时，请确认后端服务正常后重试。", "status": "error"}
            show_result(data)
    st.session_state.messages.append({"role": "assistant", "result": data})
