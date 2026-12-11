from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(
    page_title="A股低位底部形态选股雷达 V2.0",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

html_path = Path(__file__).with_name("index.html")
if not html_path.exists():
    st.error("缺少 index.html，请检查 GitHub 仓库文件。")
    st.stop()

page = html_path.read_text(encoding="utf-8")
components.html(page, height=2200, scrolling=True)
