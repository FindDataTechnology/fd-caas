# Tasks: add-video-reply-send

- [ ] 1.1 新增 `mcp-server/mcp_server/content_loop/reply_send.py`：`send_reply` 门序 +
      `PLATFORM_PROFILES` + `attach_capture` / `extract_comment_entries` / `find_comment_text` /
      `extract_reply_id` + `send_reply_on_page` + `default_driver` + `get_driver`/`set_driver`
- [ ] 1.2 `content_loop/reply.py`：`_default_transport` 调 `reply_send.send_reply`，`ReplySendError` → `ReplyError`
- [ ] 1.3 单测 `mcp-server/tests/test_content_loop_reply_send.py`（含本地 fixture 页真实浏览器 DOM 流程，
      无浏览器环境自动 skip）+ `test_content_loop_reply_tools.py` 增默认 transport 走 reply_send 用例
- [ ] 1.4 故事探针 `mcp-server/scripts/story_probe_reply_send.py`（`acc-cvl-reply-send-1/2`）
- [ ] 1.5 蓝图 `product-blueprints/caas-video-loop.yaml` v12 增 `us-cvl-reply-send` 故事 +
      `acceptance.yaml` 绑定 + `openspec validate add-video-reply-send --strict` 过
- [ ] 1.6 全量回归（pytest + 全部故事探针 + 蓝图机检）→ 归档 change → 推 main